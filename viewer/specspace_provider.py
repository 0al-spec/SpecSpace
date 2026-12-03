"""Readonly SpecGraph provider used by SpecSpace API v1."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path, PurePosixPath
from threading import RLock
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

import yaml  # type: ignore[import-untyped]

from viewer import (
    agent_surfaces,
    agent_workbench,
    capabilities_api,
    idea_to_spec_workspace,
    metrics,
    ontology_workbench,
    practical_ontology,
    product_workspace_binding,
    proposals,
    spec_compile,
    specgraph,
    specgraph_surfaces,
    specspace_hyperprompt,
)
from viewer.specpm import _build_specpm_lifecycle

SPECSPACE_API_VERSION = "v1"
SCENARIO_PROJECTION_VERSION = "spec_node_scenarios/v1"
SCENARIO_PROJECTION_MAX_BYTES = 64 * 1024
HTTP_ARTIFACT_TIMEOUT_SECONDS = 10
HTTP_ARTIFACT_CACHE_TTL_SECONDS = 30
HTTP_ARTIFACT_MAX_BYTES = 10_000_000
HTTP_ARTIFACT_PREFIX_BYTES = 4096
HTTP_PRODUCT_WORKSPACE_MAX_WORKERS = 12
ARTIFACT_CONTENT_MAX_BYTES = 1_000_000
SPECSPACE_APP_VERSION = "0.0.1"
SPECPM_REGISTRY_SOURCE_NAME = "specpm_registry"
SPECPM_REGISTRY_API_VERSION = "specpm.registry/v0"
BOOTSTRAP_WORKSPACE_ID = "specgraph-bootstrap"
PRODUCT_WORKSPACE_DECISION_ARTIFACT = "runs/product_workspace_decisions.json"
PRODUCT_WORKSPACE_DECISION_ARTIFACT_KIND = "specgraph_product_workspace_decision_index"
PRODUCT_WORKSPACE_DECISION_CONTRACT_REF = "specgraph.product-workspace-decisions.v0.1"
DECISION_LIFECYCLE_STATUSES = frozenset(
    {"idea", "stub", "outlined", "specified", "linked", "reviewed", "frozen"}
)
PRODUCT_WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
BOOTSTRAP_WORKSPACE_ALIASES = {"specgraph", "bootstrap", BOOTSTRAP_WORKSPACE_ID}
DEFAULT_PRODUCT_WORKSPACE_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "team-decision-log",
        "display_name": "Team Decision Log",
        "route": "/team-decision-log",
        "aliases": ["/team_decision_log"],
    },
)
DEFAULT_PRODUCT_WORKSPACE_IDS: frozenset[str] = frozenset(
    str(workspace["id"])
    for workspace in DEFAULT_PRODUCT_WORKSPACE_CATALOG
    if isinstance(workspace.get("id"), str)
)


def _read_regular_file(path: Path, *, max_bytes: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError("artifact is not a regular file")
        if metadata.st_size > max_bytes:
            raise OverflowError(metadata.st_size)
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
        if len(content) > max_bytes:
            raise OverflowError(len(content))
        return content
    finally:
        os.close(descriptor)


def _scenario_finding(state: str, code: str) -> dict[str, Any]:
    return {
        "schema_version": SCENARIO_PROJECTION_VERSION,
        "state": state,
        "finding": {"code": code},
    }


def _read_scenario_projection(spec_dir: Path, node: dict[str, Any]) -> dict[str, Any] | None:
    node_path = spec_dir / node["_file_name"]
    sidecar = node_path.with_suffix(".scenarios.json")
    try:
        if not stat.S_ISREG(sidecar.lstat().st_mode) or node_path.is_symlink():
            return _scenario_finding("invalid", "invalid_selection")
        raw = _read_regular_file(sidecar, max_bytes=SCENARIO_PROJECTION_MAX_BYTES + 1024)
    except FileNotFoundError:
        return None
    except OverflowError:
        return _scenario_finding("unavailable", "size_limit")
    except OSError:
        return _scenario_finding("unavailable", "source_unavailable")

    try:
        record = json.loads(raw.decode("utf-8"))
        projection = record.get("scenario_projection") if isinstance(record, dict) else None
        if not isinstance(projection, dict):
            return _scenario_finding("invalid", "invalid_projection")
        size = len(
            json.dumps(
                projection, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        )
    except (ValueError, RecursionError):
        return _scenario_finding("invalid", "invalid_projection")
    if size > SCENARIO_PROJECTION_MAX_BYTES:
        return _scenario_finding("unavailable", "size_limit")
    if record.get("node_id") != node["id"] or record.get("node_sha256") != node["_source_sha256"]:
        return _scenario_finding("unavailable", "source_mismatch")
    source = projection.get("source")
    if (
        isinstance(source, dict)
        and source.get("kind") == "specgraph_native"
        and source.get("sha256") != node["_source_sha256"]
    ):
        return _scenario_finding("unavailable", "source_mismatch")
    return projection


def normalize_product_workspace_id(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().lower().replace("_", "-")
    if PRODUCT_WORKSPACE_ID_RE.fullmatch(normalized):
        return normalized
    return None


def product_workspace_display_name(workspace_id: str) -> str:
    words = [part for part in workspace_id.split("-") if part]
    return " ".join(word[:1].upper() + word[1:] for word in words) or workspace_id


def product_workspace_route(workspace_id: str) -> str:
    return f"/{workspace_id}"


def product_workspace_artifact_base_url_map(server: Any) -> dict[str, str]:
    raw = getattr(server, "product_workspace_artifact_base_urls", None)
    if not isinstance(raw, dict):
        return {}
    urls: dict[str, str] = {}
    for key, value in raw.items():
        workspace_id = normalize_product_workspace_id(key)
        if workspace_id is None or not isinstance(value, str) or not value.strip():
            continue
        urls[workspace_id] = value.strip()
    return urls


def _validated_ontology_workbench_artifact(
    filename: str,
    payload: dict[str, Any],
) -> dict[str, Any] | None:
    envelope = {"data": payload}
    if filename == ontology_workbench.SPEC_ONTOLOGY_VALIDATION_ARTIFACT:
        status, _ = specgraph_surfaces.validate_spec_ontology_validation_envelope(envelope)
        return payload if status == HTTPStatus.OK else None
    if filename == ontology_workbench.OWNER_DECISION_IMPORT_PREVIEW_ARTIFACT:
        status, _ = specgraph_surfaces.validate_ontology_owner_decision_review_envelope(envelope)
        return payload if status == HTTPStatus.OK else None
    return payload


WORKSPACE_IDENTITY_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "workspace_id",
        "selected_workspace_id",
        "current_workspace_id",
        "requested_workspace_id",
        "target_workspace_id",
        "workspace_route",
        "route",
    }
)


def _json_contains_workspace_identity(
    value: Any,
    *,
    expected_workspace_id: str,
    expected_route: str,
) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in WORKSPACE_IDENTITY_FIELD_NAMES and item in {
                expected_workspace_id,
                expected_route,
            }:
                return True
            if _json_contains_workspace_identity(
                item,
                expected_workspace_id=expected_workspace_id,
                expected_route=expected_route,
            ):
                return True
        return False
    if isinstance(value, list):
        return any(
            _json_contains_workspace_identity(
                item,
                expected_workspace_id=expected_workspace_id,
                expected_route=expected_route,
            )
            for item in value
        )
    return False


class CapabilityContext(capabilities_api.CapabilitiesHandler, Protocol):
    """Viewer handler/server context needed for capability introspection."""


@dataclass(frozen=True)
class SourceHealth:
    name: str
    path: Path | str | None
    status: str
    item_count: int | None = None
    detail: str | None = None

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "path": str(self.path) if self.path is not None else None,
            "status": self.status,
        }
        if self.item_count is not None:
            payload["item_count"] = self.item_count
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


class SpecSpaceProvider(Protocol):
    kind: str

    def health(self) -> dict[str, Any]: ...

    def capabilities(self, handler: CapabilityContext) -> dict[str, bool]: ...

    def read_spec_graph(self) -> tuple[int, dict[str, Any]]: ...

    def read_product_workspace_decisions(self) -> tuple[int, dict[str, Any]]: ...

    def read_spec_node(self, node_id: str) -> tuple[int, dict[str, Any]]: ...

    def read_spec_markdown(
        self, root_id: str, options: spec_compile.CompileOptions
    ) -> tuple[int, dict[str, Any]]: ...

    def compile_spec_markdown(
        self,
        handler: CapabilityContext,
        root_id: str,
        options: spec_compile.CompileOptions,
        *,
        scope: str,
    ) -> tuple[int, dict[str, Any]]: ...

    def read_recent_runs(
        self, *, limit: int, since_iso: str | None
    ) -> tuple[int, dict[str, Any]]: ...

    def read_spec_activity(
        self, *, limit_raw: str | None, since_raw: str | None
    ) -> tuple[int, dict[str, Any]]: ...

    def read_implementation_work_index(
        self, *, limit_raw: str | None
    ) -> tuple[int, dict[str, Any]]: ...

    def read_proposal_spec_trace_index(self) -> tuple[int, dict[str, Any]]: ...

    def read_proposals(self) -> tuple[int, dict[str, Any]]: ...

    def read_practical_ontology(self) -> tuple[int, dict[str, Any]]: ...

    def read_ontology_workbench(self) -> tuple[int, dict[str, Any]]: ...

    def read_idea_to_spec_workspace(self) -> tuple[int, dict[str, Any]]: ...

    def read_metrics(self) -> tuple[int, dict[str, Any]]: ...

    def read_agent_surfaces(self) -> tuple[int, dict[str, Any]]: ...

    def read_artifact_catalog(self) -> tuple[int, dict[str, Any]]: ...

    def read_artifact_content(self, path: str) -> tuple[int, dict[str, Any]]: ...

    def read_ontology_semantic_review_surface(self) -> tuple[int, dict[str, Any]]: ...

    def read_ontology_review_dashboard(self) -> tuple[int, dict[str, Any]]: ...

    def read_ontology_owner_decision_review(self) -> tuple[int, dict[str, Any]]: ...

    def read_spec_ontology_validation_report(self) -> tuple[int, dict[str, Any]]: ...

    def read_specpm_lifecycle(self) -> tuple[int, dict[str, Any]]: ...


def inspect_directory_source(
    *,
    name: str,
    path: Path | None,
    pattern: str,
) -> SourceHealth:
    if path is None:
        return SourceHealth(name=name, path=None, status="not_configured")
    try:
        if not path.exists():
            return SourceHealth(name=name, path=path, status="missing")
        if not path.is_dir():
            return SourceHealth(name=name, path=path, status="not_directory")
        items = [entry for entry in path.glob(pattern) if entry.is_file()]
    except OSError as exc:
        return SourceHealth(name=name, path=path, status="unreadable", detail=str(exc))
    status = "ok" if items else "empty"
    return SourceHealth(name=name, path=path, status=status, item_count=len(items))


def inspect_root_source(*, name: str, path: Path | None) -> SourceHealth:
    if path is None:
        return SourceHealth(name=name, path=None, status="not_configured")
    try:
        if not path.exists():
            return SourceHealth(name=name, path=path, status="missing")
        if not path.is_dir():
            return SourceHealth(name=name, path=path, status="not_directory")
        next(path.iterdir(), None)
    except OSError as exc:
        return SourceHealth(name=name, path=path, status="unreadable", detail=str(exc))
    return SourceHealth(name=name, path=path, status="ok")


def source_is_readable(source: SourceHealth) -> bool:
    return source.status in {"ok", "empty"}


def optional_source_is_available(source: SourceHealth) -> bool:
    return source.status == "not_configured" or source_is_readable(source)


def _optional_env(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def deployment_metadata() -> dict[str, Any]:
    return {
        "version": _optional_env("SPECSPACE_VERSION") or SPECSPACE_APP_VERSION,
        "commit": _optional_env("SPECSPACE_RELEASE_COMMIT"),
        "created_at": _optional_env("SPECSPACE_RELEASE_CREATED_AT"),
        "api_image_ref": _optional_env("SPECSPACE_API_IMAGE_REF"),
        "ui_image_ref": _optional_env("SPECSPACE_UI_IMAGE_REF"),
    }


def specpm_registry_source(registry_url: Any) -> dict[str, Any]:
    if not isinstance(registry_url, str) or not registry_url.strip():
        return SourceHealth(
            name=SPECPM_REGISTRY_SOURCE_NAME,
            path=None,
            status="not_configured",
        ).to_json()
    normalized = registry_url.strip().rstrip("/")
    return SourceHealth(
        name=SPECPM_REGISTRY_SOURCE_NAME,
        path=normalized,
        status="configured",
        detail="Read-only SpecPM registry metadata source.",
    ).to_json()


def _download_filename(root_id: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", root_id).strip("._-")
    return f"{stem or 'spec'}.md"


def build_spec_markdown_response(
    *,
    nodes: list[dict[str, Any]],
    load_errors: list[dict[str, Any]],
    root_id: str,
    options: spec_compile.CompileOptions,
    source: dict[str, Any],
) -> tuple[HTTPStatus, dict[str, Any]]:
    nodes_by_id = spec_compile.index_nodes(nodes)
    invalid_node_count = len(nodes) - len(nodes_by_id)
    if not nodes_by_id and (load_errors or invalid_node_count):
        invalid_nodes = [
            {
                "file_name": raw.get("_file_name", "unknown.yaml"),
                "message": "Missing or invalid 'id' field.",
            }
            for raw in nodes
            if not isinstance(raw.get("id"), str) or not raw.get("id", "").strip()
        ]
        return HTTPStatus.UNPROCESSABLE_ENTITY, {
            "api_version": SPECSPACE_API_VERSION,
            "error": "SpecGraph provider data contains no exportable spec nodes.",
            "reason": "invalid_provider_data",
            "root_id": root_id,
            "load_errors": load_errors,
            "invalid_nodes": invalid_nodes,
            "source": source,
        }
    if root_id not in nodes_by_id:
        return HTTPStatus.NOT_FOUND, {
            "api_version": SPECSPACE_API_VERSION,
            "error": f"Spec node '{root_id}' not found",
            "root_id": root_id,
            "source": source,
        }

    result = spec_compile.compile_spec_tree(nodes_by_id, root_id, options)
    return HTTPStatus.OK, {
        "api_version": SPECSPACE_API_VERSION,
        "root_id": root_id,
        "markdown": result.markdown,
        "manifest": {
            **result.manifest(),
            "load_errors": load_errors,
        },
        "source": source,
        "download_filename": _download_filename(root_id),
    }


def build_hyperprompt_compile_unavailable_response(
    handler: CapabilityContext,
    provider: SpecSpaceProvider,
) -> tuple[HTTPStatus, dict[str, Any]]:
    capabilities = provider.capabilities(handler)
    diagnostic = capabilities_api.build_hyperprompt_compile_diagnostic(
        handler,
        provider_kind=provider.kind,
    )
    return HTTPStatus.SERVICE_UNAVAILABLE, {
        "api_version": SPECSPACE_API_VERSION,
        "error": "Hyperprompt compile is not available.",
        "reason": "hyperprompt_compile_unavailable",
        "provider": {
            "kind": provider.kind,
            "read_only": True,
        },
        "capabilities": {
            **capabilities,
            "hyperprompt_compile": bool(diagnostic.get("available")),
        },
        "diagnostic": diagnostic,
    }


def compile_spec_markdown_with_provider(
    provider: SpecSpaceProvider,
    handler: CapabilityContext,
    root_id: str,
    options: spec_compile.CompileOptions,
    *,
    scope: str,
) -> tuple[int, dict[str, Any]]:
    diagnostic = capabilities_api.build_hyperprompt_compile_diagnostic(
        handler,
        provider_kind=provider.kind,
    )
    if not bool(diagnostic.get("available")):
        return build_hyperprompt_compile_unavailable_response(handler, provider)

    export_status, export_payload = provider.read_spec_markdown(root_id, options)
    if export_status != HTTPStatus.OK:
        return export_status, export_payload

    markdown = export_payload.get("markdown")
    manifest = export_payload.get("manifest")
    source = export_payload.get("source")
    if (
        not isinstance(markdown, str)
        or not isinstance(manifest, dict)
        or not isinstance(source, dict)
    ):
        return HTTPStatus.INTERNAL_SERVER_ERROR, {
            "api_version": SPECSPACE_API_VERSION,
            "error": "Spec Markdown export response was incomplete.",
        }

    server = handler.server
    limits, limit_error = capabilities_api.hyperprompt_compile_limits(server)
    if limit_error is not None:
        return build_hyperprompt_compile_unavailable_response(handler, provider)
    work_dir = Path(getattr(server, "hyperprompt_work_dir"))
    binary_path = str(
        getattr(server, "hyperprompt_resolved_binary") or getattr(server, "hyperprompt_binary")
    )
    default_binary = str(getattr(server, "hyperprompt_binary"))
    repo_root = Path(getattr(server, "repo_root"))
    compile_status, compile_payload = specspace_hyperprompt.compile_spec_markdown_export(
        work_dir=work_dir,
        root_id=root_id,
        scope=scope,
        markdown=markdown,
        manifest=manifest,
        source=source,
        options=options,
        binary_path=binary_path,
        default_hyperprompt_binary=default_binary,
        repo_root=repo_root,
        timeout_seconds=limits["timeout_seconds"],
        max_input_bytes=limits["max_input_bytes"],
        max_output_bytes=limits["max_output_bytes"],
        bundle_retention_count=limits["bundle_retention_count"],
    )
    response: dict[str, Any] = {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "specspace_hyperprompt_compile",
        "root_id": root_id,
        "scope": scope,
        "source": source,
        "export": {
            "manifest": {
                **manifest,
                "scope": scope,
            },
            "download_filename": export_payload.get("download_filename"),
        },
        "compile": compile_payload,
    }
    if compile_status != HTTPStatus.OK:
        response["error"] = compile_payload.get("error", "Hyperprompt compile failed.")
    return compile_status, response


def artifact_group(path: str) -> str:
    if path == "artifact_manifest.json":
        return "manifest"
    if path.endswith("ontology.normalized.json"):
        return "ontology_ir"
    if path.startswith("runs/ontology"):
        return "ontology"
    if path.startswith("runs/"):
        return "runs"
    if path.startswith("specs/"):
        return "specs"
    if path.startswith("tests/fixtures/ontology_import/"):
        return "ontology_ir"
    return path.split("/", 1)[0] if "/" in path else "root"


def artifact_label(path: str) -> str:
    name = PurePosixPath(path).name
    if name.endswith(".json"):
        name = name.removesuffix(".json")
    return name.replace("_", " ")


def artifact_catalog_summary(artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    root_counts: dict[str, int] = {}
    group_counts: dict[str, int] = {}
    for artifact in artifacts:
        root = str(artifact.get("root") or "root")
        group = str(artifact.get("group") or "root")
        root_counts[root] = root_counts.get(root, 0) + 1
        group_counts[group] = group_counts.get(group, 0) + 1
    return {
        "artifact_count": len(artifacts),
        "runs_count": group_counts.get("runs", 0) + group_counts.get("ontology", 0),
        "ontology_artifact_count": group_counts.get("ontology", 0),
        "ontology_ir_count": group_counts.get("ontology_ir", 0),
        "root_counts": root_counts,
        "group_counts": group_counts,
    }


def build_artifact_catalog(
    *,
    source: dict[str, Any],
    artifacts: list[dict[str, Any]],
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ordered = sorted(
        artifacts,
        key=lambda item: (
            0 if item.get("group") in {"ontology", "ontology_ir"} else 1,
            str(item.get("group") or ""),
            str(item.get("path") or ""),
        ),
    )
    payload: dict[str, Any] = {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "specspace_artifact_catalog",
        "schema_version": 1,
        "read_only": True,
        "source": source,
        "summary": artifact_catalog_summary(ordered),
        "artifacts": ordered,
    }
    if manifest is not None:
        payload["manifest"] = {
            "generated_at": manifest.get("generated_at"),
            "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            "safety_gate": manifest.get("safety_gate")
            if isinstance(manifest.get("safety_gate"), dict)
            else None,
        }
    return payload


def _manifest_declares(manifest: dict[str, Any], path: str) -> bool:
    files = manifest.get("files")
    return isinstance(files, list) and any(
        isinstance(entry, dict) and safe_manifest_path(entry.get("path")) == path for entry in files
    )


def _manifest_digest(manifest: dict[str, Any], path: str) -> str | None:
    files = manifest.get("files")
    if not isinstance(files, list):
        return None
    return next(
        (
            entry.get("sha256")
            for entry in files
            if isinstance(entry, dict)
            and safe_manifest_path(entry.get("path")) == path
            and isinstance(entry.get("sha256"), str)
        ),
        None,
    )


def _decisions_unavailable(workspace_id: str) -> tuple[HTTPStatus, dict[str, Any]]:
    return HTTPStatus.OK, {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": PRODUCT_WORKSPACE_DECISION_ARTIFACT_KIND,
        "schema_version": 1,
        "contract_ref": PRODUCT_WORKSPACE_DECISION_CONTRACT_REF,
        "workspace_id": workspace_id,
        "status": "unavailable",
        "available": False,
        "reason": "artifact_not_published",
        "decisions": [],
    }


def _decisions_invalid(workspace_id: str, detail: str) -> tuple[HTTPStatus, dict[str, Any]]:
    return HTTPStatus.SERVICE_UNAVAILABLE, {
        "api_version": SPECSPACE_API_VERSION,
        "error": "Product workspace Decision artifact is invalid.",
        "reason": "invalid_product_workspace_decisions_artifact",
        "workspace_id": workspace_id,
        "detail": detail,
    }


def _validate_product_workspace_decisions(
    payload: Any,
    workspace_id: str,
) -> tuple[HTTPStatus, dict[str, Any]]:
    if not isinstance(payload, dict):
        return _decisions_invalid(workspace_id, "artifact root must be an object")
    if (
        payload.get("artifact_kind") != PRODUCT_WORKSPACE_DECISION_ARTIFACT_KIND
        or payload.get("schema_version") != 1
        or payload.get("contract_ref") != PRODUCT_WORKSPACE_DECISION_CONTRACT_REF
        or payload.get("status") != "ready"
        or payload.get("workspace_id") != workspace_id
    ):
        return _decisions_invalid(
            workspace_id, "artifact envelope or workspace identity does not match"
        )
    summary = payload.get("summary")
    decisions = payload.get("decisions")
    if not isinstance(summary, dict) or not isinstance(decisions, list):
        return _decisions_invalid(workspace_id, "summary and decisions collection are required")
    if summary.get("decision_count") != len(decisions):
        return _decisions_invalid(workspace_id, "decision_count does not match the collection")
    ids: set[str] = set()
    keys: set[str] = set()
    for item in decisions:
        if not isinstance(item, dict):
            return _decisions_invalid(workspace_id, "each Decision must be an object")
        for field_name in (
            "id",
            "key",
            "title",
            "status",
            "created_at",
            "updated_at",
            "statement",
            "rationale",
        ):
            value = item.get(field_name)
            if not isinstance(value, str) or not value:
                return _decisions_invalid(
                    workspace_id, f"Decision field {field_name} is missing or invalid"
                )
        if item["status"] not in DECISION_LIFECYCLE_STATUSES:
            return _decisions_invalid(
                workspace_id, "Decision status is not a recognized lifecycle value"
            )
        if (
            not isinstance(item.get("revision"), int)
            or isinstance(item.get("revision"), bool)
            or item["revision"] <= 0
        ):
            return _decisions_invalid(workspace_id, "Decision revision must be a positive integer")
        provenance = item.get("provenance")
        if (
            not isinstance(provenance, dict)
            or not isinstance(provenance.get("authority"), str)
            or not provenance["authority"].strip()
        ):
            return _decisions_invalid(workspace_id, "Decision provenance.authority is required")
        authored_by = provenance.get("authored_by")
        if authored_by is not None and (not isinstance(authored_by, str) or not authored_by):
            return _decisions_invalid(
                workspace_id, "Decision provenance.authored_by must be a non-empty string"
            )
        sources = provenance.get("sources")
        if sources is not None:
            if not isinstance(sources, list):
                return _decisions_invalid(
                    workspace_id, "Decision provenance.sources must be a list"
                )
            for source in sources:
                if not isinstance(source, dict) or safe_manifest_path(source.get("doc")) is None:
                    return _decisions_invalid(
                        workspace_id, "each provenance source requires a safe relative doc"
                    )
                section = source.get("section")
                if section is not None and (not isinstance(section, str) or not section):
                    return _decisions_invalid(
                        workspace_id, "provenance source section must be a non-empty string"
                    )
        source_ref = safe_manifest_path(item.get("source_ref"))
        if source_ref is None or not source_ref.startswith("specs/"):
            return _decisions_invalid(workspace_id, "source_ref must be a safe relative specs path")
        digest = item.get("source_sha256")
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            return _decisions_invalid(
                workspace_id, "source_sha256 must be a lowercase SHA-256 digest"
            )
        decision_id, key = item["id"], item["key"]
        if not isinstance(decision_id, str) or not isinstance(key, str):
            return _decisions_invalid(workspace_id, "Decision id and key must be strings")
        if decision_id in ids or key in keys:
            return _decisions_invalid(workspace_id, "Decision ids and keys must be unique")
        ids.add(decision_id)
        keys.add(key)
        alternatives = item.get("alternatives_considered")
        if alternatives is not None and not isinstance(alternatives, list):
            return _decisions_invalid(workspace_id, "alternatives_considered must be a list")
        if "lifecycle" in item:
            lifecycle = item["lifecycle"]
            if not isinstance(lifecycle, dict):
                return _decisions_invalid(workspace_id, "lifecycle must be an object")
            superseded_by = lifecycle.get("supersededBy")
            if superseded_by is not None and (
                not isinstance(superseded_by, str) or not superseded_by.strip()
            ):
                return _decisions_invalid(
                    workspace_id,
                    "lifecycle.supersededBy must be a non-empty key or null",
                )
    return HTTPStatus.OK, {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": PRODUCT_WORKSPACE_DECISION_ARTIFACT_KIND,
        "schema_version": 1,
        "contract_ref": PRODUCT_WORKSPACE_DECISION_CONTRACT_REF,
        "workspace_id": workspace_id,
        "status": "available",
        "available": True,
        "summary": {"decision_count": len(decisions)},
        "decisions": sorted(decisions, key=lambda item: item["source_ref"]),
        "source": {
            "provider": "product_workspace",
            "artifact_path": PRODUCT_WORKSPACE_DECISION_ARTIFACT,
            "read_only": True,
        },
    }


def decode_artifact_content(
    *,
    path: str,
    text: str,
    source: dict[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "specspace_artifact_content",
        "schema_version": 1,
        "read_only": True,
        "path": path,
        "source": source,
        "size_bytes": len(text.encode("utf-8")),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        payload["content_kind"] = "text"
        payload["text"] = text
        return payload
    payload["content_kind"] = "json"
    payload["data"] = data
    if isinstance(data, dict):
        payload["json_summary"] = {
            "artifact_kind": data.get("artifact_kind"),
            "schema_version": data.get("schema_version"),
            "top_level_keys": sorted(data.keys()),
        }
    return payload


ONTOLOGY_DIAGRAM_ARTIFACT = "ontology.graph.json"

WORKSPACE_RAW_PREVIEW_RUN_ARTIFACTS: tuple[str, ...] = tuple(
    filename
    for filename in idea_to_spec_workspace.WORKSPACE_RUN_ARTIFACTS
    if filename != idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_SEED_ARTIFACT
    and filename not in idea_to_spec_workspace.IDEA_MATURITY_ARTIFACTS
    and filename
    not in {
        idea_to_spec_workspace.CANDIDATE_OVERVIEW_ARTIFACT,
        idea_to_spec_workspace.SPECSPACE_REAL_IDEA_ANSWER_IMPORT_PREVIEW_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_CONTINUATION_REPORT_ARTIFACT,
        idea_to_spec_workspace.PLATFORM_REAL_IDEA_ENTRY_INTAKE_EXECUTION_REPORT_ARTIFACT,
    }
) + (ONTOLOGY_DIAGRAM_ARTIFACT,)

PRE_CANDIDATE_WORKSPACE_ARTIFACTS: frozenset[str] = frozenset(
    {
        idea_to_spec_workspace.PLATFORM_PRODUCT_WORKSPACE_INITIALIZATION_PLAN_ARTIFACT,
        idea_to_spec_workspace.PLATFORM_PRODUCT_WORKSPACE_INITIALIZATION_EXECUTION_REQUEST_ARTIFACT,
        idea_to_spec_workspace.PLATFORM_PRODUCT_WORKSPACE_INITIALIZATION_EXECUTION_REPORT_ARTIFACT,
        idea_to_spec_workspace.PLATFORM_REAL_IDEA_ENTRY_INTAKE_EXECUTION_REPORT_ARTIFACT,
        idea_to_spec_workspace.IDEA_INTAKE_CLARIFICATION_REQUESTS_ARTIFACT,
        idea_to_spec_workspace.IDEA_INTAKE_CLARIFICATION_ANSWERS_ARTIFACT,
        idea_to_spec_workspace.IDEA_INTAKE_ANSWER_RERUN_INPUT_ARTIFACT,
        idea_to_spec_workspace.CLARIFIED_USER_IDEA_INTAKE_SESSION_ARTIFACT,
        idea_to_spec_workspace.CLARIFIED_USER_IDEA_INTAKE_SOURCE_ARTIFACT,
        idea_to_spec_workspace.IDEA_INTAKE_CLARIFICATION_RERUN_REPORT_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_TEMPLATE_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_TEMPLATE_DIRECT_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_AUTHORING_REPORT_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_AUTHORING_REPORT_DIRECT_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_SET_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_SET_DIRECT_ARTIFACT,
        idea_to_spec_workspace.SPECSPACE_REAL_IDEA_ANSWER_IMPORT_PREVIEW_ARTIFACT,
        idea_to_spec_workspace.SPECSPACE_REAL_IDEA_ANSWER_IMPORT_PREVIEW_DIRECT_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_CONTINUATION_REPORT_ARTIFACT,
        idea_to_spec_workspace.REAL_IDEA_ANSWER_CONTINUATION_REPORT_DIRECT_ARTIFACT,
    }
)


PUBLIC_SAFE_RUN_ARTIFACT_FILENAMES: frozenset[str] = frozenset(
    {
        "spec_activity_feed.json",
        "implementation_work_index.json",
        *WORKSPACE_RAW_PREVIEW_RUN_ARTIFACTS,
        specgraph_surfaces.ONTOLOGY_SEMANTIC_REVIEW_SURFACE_FILENAME,
        specgraph_surfaces.ONTOLOGY_REVIEW_DASHBOARD_FILENAME,
        specgraph_surfaces.ONTOLOGY_OWNER_DECISION_REVIEW_FILENAME,
        specgraph_surfaces.SPEC_ONTOLOGY_VALIDATION_FILENAME,
        *ontology_workbench.WORKBENCH_PUBLIC_SAFE_RUN_ARTIFACTS,
        *proposals.PROPOSAL_ARTIFACTS.values(),
        *metrics.METRICS_ARTIFACTS.values(),
        *agent_surfaces.AGENT_SURFACE_ARTIFACTS.values(),
    }
)


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: Any, default: str = "") -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def _candidate_edge_kind(value: Any) -> str:
    edge_kind = _text(value, "relates_to")
    return edge_kind if edge_kind in specgraph.EDGE_KINDS else "relates_to"


def _candidate_graph_to_spec_nodes(candidate_graph: dict[str, Any]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for node in _records(candidate_graph.get("nodes")):
        node_id = _text(node.get("id"))
        if not node_id:
            continue
        requirements = _records(node.get("requirements"))
        acceptance_criteria = _records(node.get("acceptance_criteria"))
        by_id[node_id] = {
            "id": node_id,
            "_file_name": f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}#{node_id}",
            "title": _text(node.get("title"), node_id),
            "kind": _text(node.get("kind"), "candidate_spec"),
            "status": _text(node.get("status"), "candidate"),
            "maturity": node.get("maturity")
            if isinstance(node.get("maturity"), (int, float))
            else None,
            "inputs": [f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}"],
            "outputs": [],
            "acceptance": [
                _text(item.get("statement"), _text(item.get("id"), "acceptance criterion"))
                for item in acceptance_criteria
            ],
            "acceptance_evidence": [],
            "depends_on": [],
            "refines": [],
            "relates_to": [],
            "last_outcome": "candidate_graph_read_model",
            "presence": {"state": "candidate_only"},
            "authority_class": "candidate_product_spec",
            "specification": {
                "objective": _text(node.get("description"), _text(node.get("title"), node_id)),
                "requirements": requirements,
                "acceptance_criteria": acceptance_criteria,
                "claims": _records(node.get("claims")),
                "gaps": _records(node.get("gaps")),
                "ontology_refs": [
                    item for item in node.get("ontology_refs", []) if isinstance(item, str) and item
                ]
                if isinstance(node.get("ontology_refs"), list)
                else [],
            },
        }

    for edge in _records(candidate_graph.get("edges")):
        source_id = _text(edge.get("source_id") or edge.get("source") or edge.get("from"))
        target_id = _text(edge.get("target_id") or edge.get("target") or edge.get("to"))
        if not source_id or not target_id or source_id not in by_id:
            continue
        edge_kind = _candidate_edge_kind(
            edge.get("edge_kind") or edge.get("relation_kind") or edge.get("kind")
        )
        by_id[source_id][edge_kind].append(target_id)

    return list(by_id.values())


def _empty_spec_activity_feed(*, source: dict[str, Any]) -> dict[str, Any]:
    prompt_overlay = {
        "scope": "visible_entries",
        "label": "No product workspace activity",
        "status_counts": {},
        "drift_group_count": 0,
        "drift_groups": [],
    }
    return {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "spec_activity_feed",
        "schema_version": 1,
        "generated_at": _now_iso(),
        "source_artifacts": {},
        "entry_count": 0,
        "entries": [],
        "summary": {
            "entry_count": 0,
            "event_type_counts": {},
            "spec_event_counts": {},
            "prompt_overlay": prompt_overlay,
        },
        "viewer_projection": {
            "event_type": {},
            "spec_id": {},
            "named_filters": {},
            "prompt_overlay": prompt_overlay,
        },
        "viewer_contract": {
            "contract_doc": "product_workspace_read_model",
            "recommended_endpoint": "/api/v1/spec-activity",
            "source_artifact": idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT,
        },
        "canonical_mutations_allowed": False,
        "tracked_artifacts_written": False,
        "source": source,
    }


def _empty_implementation_work_index(*, source: dict[str, Any]) -> dict[str, Any]:
    return {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "implementation_work_index",
        "schema_version": 1,
        "generated_at": _now_iso(),
        "policy_reference": {
            "artifact_path": "product_workspace_read_model",
            "artifact_sha256": "0" * 64,
            "version": 1,
        },
        "source_delta_snapshot": {
            "artifact_path": idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT,
            "generated_at": _now_iso(),
            "status": "empty_delta",
            "next_gap": "product_workspace_spec_only",
        },
        "entry_count": 0,
        "entries": [],
        "viewer_projection": {
            "readiness": {},
            "next_gap": {},
            "named_filters": {},
        },
        "implementation_backlog": {
            "entry_count": 0,
            "grouped_by_next_gap": {},
            "items": [],
        },
        "canonical_mutations_allowed": False,
        "runtime_code_mutations_allowed": False,
        "source": source,
    }


def _empty_proposal_spec_trace_index(*, source: dict[str, Any]) -> dict[str, Any]:
    return {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "proposal_spec_trace_index",
        "schema_version": 1,
        "generated_at": _now_iso(),
        "source_artifacts": {},
        "entry_count": 0,
        "entries": [],
        "lane_ref_count": 0,
        "lane_refs": [],
        "summary": {
            "entry_count": 0,
            "lane_ref_count": 0,
            "spec_ref_count": 0,
            "authority_counts": {},
            "trace_status_counts": {},
        },
        "viewer_projection": {
            "spec_id": {},
            "authority": {},
            "trace_status": {},
            "named_filters": {},
        },
        "viewer_contract": {
            "contract_doc": "product_workspace_read_model",
            "read_only": True,
        },
        "canonical_mutations_allowed": False,
        "tracked_artifacts_written": False,
        "source": source,
    }


@dataclass(frozen=True)
class FileSpecGraphProvider:
    """Readonly file-backed provider over SpecGraph nodes and runs artifacts."""

    kind = "file"
    spec_nodes_dir: Path | None
    runs_dir: Path | None
    specgraph_dir: Path | None = None

    def spec_nodes_health(self) -> SourceHealth:
        return inspect_directory_source(
            name="spec_nodes",
            path=self.spec_nodes_dir,
            pattern="*.yaml",
        )

    def runs_health(self) -> SourceHealth:
        return inspect_directory_source(
            name="runs",
            path=self.runs_dir,
            pattern="*.json",
        )

    def specgraph_health(self) -> SourceHealth:
        return inspect_root_source(name="specgraph_root", path=self.specgraph_dir)

    def health(self) -> dict[str, Any]:
        spec_nodes = self.spec_nodes_health()
        runs = self.runs_health()
        specgraph_root = self.specgraph_health()
        if not source_is_readable(spec_nodes):
            status = "unavailable"
        elif optional_source_is_available(runs) and optional_source_is_available(specgraph_root):
            status = "ok"
        else:
            status = "degraded"
        return {
            "api_version": SPECSPACE_API_VERSION,
            "deployment": deployment_metadata(),
            "provider": "file",
            "read_only": True,
            "status": status,
            "sources": {
                "spec_nodes": spec_nodes.to_json(),
                "runs": runs.to_json(),
                "specgraph_root": specgraph_root.to_json(),
            },
        }

    def capabilities(self, handler: CapabilityContext) -> dict[str, bool]:
        return capabilities_api.build_capabilities(handler)

    def _spec_nodes_unavailable(self) -> tuple[HTTPStatus, dict[str, Any]] | None:
        source = self.spec_nodes_health()
        if source_is_readable(source):
            return None
        return (
            HTTPStatus.SERVICE_UNAVAILABLE,
            {
                "error": "SpecGraph spec nodes source is not readable.",
                "source": source.to_json(),
            },
        )

    def _runs_unavailable(self) -> tuple[HTTPStatus, dict[str, Any]] | None:
        source = self.runs_health()
        if source_is_readable(source):
            return None
        return (
            HTTPStatus.SERVICE_UNAVAILABLE,
            {
                "error": "SpecGraph runs source is not readable.",
                "source": source.to_json(),
            },
        )

    def read_spec_graph(self) -> tuple[HTTPStatus, dict[str, Any]]:
        unavailable = self._spec_nodes_unavailable()
        if unavailable is not None:
            return unavailable
        assert self.spec_nodes_dir is not None
        payload = specgraph.collect_spec_graph_api(self.spec_nodes_dir)
        return HTTPStatus.OK, {"api_version": SPECSPACE_API_VERSION, **payload}

    def read_product_workspace_decisions(self) -> tuple[HTTPStatus, dict[str, Any]]:
        return _decisions_unavailable(BOOTSTRAP_WORKSPACE_ID)

    def read_spec_node(self, node_id: str) -> tuple[HTTPStatus, dict[str, Any]]:
        unavailable = self._spec_nodes_unavailable()
        if unavailable is not None:
            return unavailable
        assert self.spec_nodes_dir is not None
        nodes, _ = specgraph.load_spec_nodes(self.spec_nodes_dir, include_source_digest=True)
        detail = specgraph.get_spec_node_detail(nodes, node_id)
        if detail is None:
            return HTTPStatus.NOT_FOUND, {"error": f"Spec node '{node_id}' not found"}
        payload = {"api_version": SPECSPACE_API_VERSION, "node_id": node_id, "data": detail}
        node = next(raw for raw in nodes if raw.get("id") == node_id)
        projection = _read_scenario_projection(self.spec_nodes_dir, node)
        if projection is not None:
            payload["scenario_projection"] = projection
        return HTTPStatus.OK, payload

    def read_spec_markdown(
        self, root_id: str, options: spec_compile.CompileOptions
    ) -> tuple[HTTPStatus, dict[str, Any]]:
        unavailable = self._spec_nodes_unavailable()
        if unavailable is not None:
            return unavailable
        assert self.spec_nodes_dir is not None
        nodes, load_errors = specgraph.load_spec_nodes(self.spec_nodes_dir)
        return build_spec_markdown_response(
            nodes=nodes,
            load_errors=load_errors,
            root_id=root_id,
            options=options,
            source={
                "provider": "file",
                "read_only": True,
                "spec_nodes": str(self.spec_nodes_dir),
            },
        )

    def compile_spec_markdown(
        self,
        handler: CapabilityContext,
        root_id: str,
        options: spec_compile.CompileOptions,
        *,
        scope: str,
    ) -> tuple[int, dict[str, Any]]:
        return compile_spec_markdown_with_provider(self, handler, root_id, options, scope=scope)

    def read_recent_runs(
        self, *, limit: int, since_iso: str | None
    ) -> tuple[HTTPStatus, dict[str, Any]]:
        unavailable = self._runs_unavailable()
        if unavailable is not None:
            return unavailable
        assert self.runs_dir is not None
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            **specgraph_surfaces.collect_recent_runs(
                self.runs_dir, limit=limit, since_iso=since_iso
            ),
        }

    def read_spec_activity(
        self, *, limit_raw: str | None, since_raw: str | None
    ) -> tuple[int, dict[str, Any]]:
        return specgraph_surfaces.read_spec_activity(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
            limit_raw=limit_raw,
            since_raw=since_raw,
        )

    def read_implementation_work_index(
        self, *, limit_raw: str | None
    ) -> tuple[int, dict[str, Any]]:
        return specgraph_surfaces.read_implementation_work_index(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
            limit_raw=limit_raw,
        )

    def read_proposal_spec_trace_index(self) -> tuple[int, dict[str, Any]]:
        if self.runs_dir is None:
            return HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "SpecGraph runs source is not configured.",
                "source": self.runs_health().to_json(),
            }
        return specgraph_surfaces.read_runs_artifact(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
            filename="proposal_spec_trace_index.json",
            build_hint="`make viewer-surfaces` in SpecGraph",
        )

    def read_proposals(self) -> tuple[int, dict[str, Any]]:
        return proposals.read_file_proposal_index(
            runs_dir=self.runs_dir,
            specgraph_dir=self.specgraph_dir,
        )

    def _read_local_runs_json(self, filename: str) -> dict[str, Any] | None:
        if self.runs_dir is None:
            return None
        path = self.runs_dir / filename
        if not path.exists() or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _read_local_normalized_ir(
        self, package_index: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if not package_index:
            return None
        packages = package_index.get("packages")
        package = (
            packages[0]
            if isinstance(packages, list) and packages and isinstance(packages[0], dict)
            else None
        )
        if not package:
            return None
        raw_path = package.get("materialized_ir")
        if not isinstance(raw_path, str):
            return None
        relative = PurePosixPath(raw_path)
        if relative.is_absolute() or ".." in relative.parts:
            return None
        relative_path = Path(*relative.parts)
        roots: list[Path] = []
        if self.specgraph_dir is not None:
            roots.append(self.specgraph_dir)
        if self.runs_dir is not None:
            roots.append(self.runs_dir.parent)
        if (
            self.spec_nodes_dir is not None
            and self.spec_nodes_dir.name == "nodes"
            and self.spec_nodes_dir.parent.name == "specs"
        ):
            roots.append(self.spec_nodes_dir.parent.parent)
        for root in roots:
            path = root / relative_path
            if not path.exists() or not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
            return data if isinstance(data, dict) else None
        return None

    def _read_practical_ontology_artifacts(self) -> dict[str, Any]:
        filenames = (
            practical_ontology.PACKAGE_INDEX_ARTIFACT,
            practical_ontology.BINDING_PREVIEW_ARTIFACT,
            practical_ontology.GAP_INDEX_ARTIFACT,
            practical_ontology.COMPATIBILITY_DIFF_PREVIEW_ARTIFACT,
            practical_ontology.GOVERNANCE_EVIDENCE_INDEX_ARTIFACT,
        )
        artifacts = {
            filename: payload
            for filename in filenames
            if (payload := self._read_local_runs_json(filename)) is not None
        }
        normalized_ir = self._read_local_normalized_ir(
            artifacts.get(practical_ontology.PACKAGE_INDEX_ARTIFACT)
        )
        if normalized_ir is not None:
            artifacts[practical_ontology.NORMALIZED_IR_ARTIFACT_KEY] = normalized_ir
        return artifacts

    def read_practical_ontology(self) -> tuple[int, dict[str, Any]]:
        unavailable = self._spec_nodes_unavailable()
        if unavailable is not None:
            return unavailable
        assert self.spec_nodes_dir is not None
        seed_path = self.spec_nodes_dir / "SG-SPEC-0001.yaml"
        curated_seed_source_ref = (
            practical_ontology.CURATED_SOURCE_REF
            if seed_path.exists() and seed_path.is_file()
            else practical_ontology.CONCEPTUAL_CURATED_SOURCE_REF
        )
        return HTTPStatus.OK, practical_ontology.build_practical_ontology(
            nodes=[],
            load_errors=[],
            proposal_markdown={"entry_count": 0},
            source={
                "provider": "file",
                "read_only": True,
                "spec_nodes": str(self.spec_nodes_dir),
                "specgraph_dir": str(self.specgraph_dir)
                if self.specgraph_dir is not None
                else None,
                "curated_seed_source_ref": curated_seed_source_ref,
            },
            ontology_artifacts=self._read_practical_ontology_artifacts(),
        )

    def _read_ontology_workbench_artifacts(self) -> dict[str, Any]:
        artifacts = self._read_practical_ontology_artifacts()
        for filename in ontology_workbench.ADDITIONAL_RUN_ARTIFACTS:
            if filename in artifacts:
                continue
            payload = self._read_local_runs_json(filename)
            if payload is None:
                continue
            validated = _validated_ontology_workbench_artifact(filename, payload)
            if validated is not None:
                artifacts[filename] = validated
        return artifacts

    def read_ontology_workbench(self) -> tuple[int, dict[str, Any]]:
        status, practical_payload = self.read_practical_ontology()
        if status != HTTPStatus.OK:
            return status, practical_payload
        return HTTPStatus.OK, ontology_workbench.build_ontology_workbench(
            practical=practical_payload,
            artifacts=self._read_ontology_workbench_artifacts(),
            source={
                "provider": "file",
                "read_only": True,
                "runs_dir": str(self.runs_dir) if self.runs_dir is not None else None,
                "specgraph_dir": str(self.specgraph_dir)
                if self.specgraph_dir is not None
                else None,
            },
        )

    def _read_idea_to_spec_workspace_artifacts(self) -> dict[str, Any]:
        return {
            filename: payload
            for filename in idea_to_spec_workspace.WORKSPACE_RUN_ARTIFACTS
            if (payload := self._read_local_runs_json(filename)) is not None
        }

    def read_idea_to_spec_workspace(self) -> tuple[int, dict[str, Any]]:
        return HTTPStatus.OK, idea_to_spec_workspace.build_idea_to_spec_workspace(
            artifacts=self._read_idea_to_spec_workspace_artifacts(),
            source={
                "provider": "file",
                "read_only": True,
                "runs_dir": str(self.runs_dir) if self.runs_dir is not None else None,
                "specgraph_dir": str(self.specgraph_dir)
                if self.specgraph_dir is not None
                else None,
            },
        )

    def read_metrics(self) -> tuple[int, dict[str, Any]]:
        return metrics.read_file_metrics_index(runs_dir=self.runs_dir)

    def read_agent_surfaces(self) -> tuple[int, dict[str, Any]]:
        return agent_surfaces.read_file_agent_surface_index(runs_dir=self.runs_dir)

    def _local_materialized_ir_files(self) -> list[tuple[str, Path]]:
        package_index = self._read_local_runs_json(practical_ontology.PACKAGE_INDEX_ARTIFACT)
        if not package_index:
            return []
        packages = package_index.get("packages")
        if not isinstance(packages, list):
            return []
        candidates: list[tuple[str, Path]] = []
        roots: list[Path] = []
        if self.specgraph_dir is not None:
            roots.append(self.specgraph_dir)
        if self.runs_dir is not None:
            roots.append(self.runs_dir.parent)
        if (
            self.spec_nodes_dir is not None
            and self.spec_nodes_dir.name == "nodes"
            and self.spec_nodes_dir.parent.name == "specs"
        ):
            roots.append(self.spec_nodes_dir.parent.parent)
        for package in packages:
            if not isinstance(package, dict):
                continue
            raw_path = package.get("materialized_ir")
            safe_path = safe_manifest_path(raw_path)
            if safe_path is None:
                continue
            relative = Path(*PurePosixPath(safe_path).parts)
            for root in roots:
                path = root / relative
                if path.exists() and path.is_file():
                    candidates.append((safe_path, path))
                    break
        return candidates

    def _resolve_reviewable_candidate_files(
        self,
        rows: Any,
        *,
        artifact_run_dir_ref: str | None = None,
    ) -> list[tuple[str, Path]]:
        if self.runs_dir is None or not self.runs_dir.is_dir():
            return []
        try:
            allowed_root = self.runs_dir.resolve(strict=True)
        except OSError:
            return []
        if not isinstance(rows, list):
            return []
        if artifact_run_dir_ref is not None:
            required_prefix = artifact_run_dir_ref.rstrip("/") + "/"
        elif self.runs_dir.parent.name == "runs":
            required_prefix = f"runs/{self.runs_dir.name}/"
        else:
            required_prefix = "runs/"
        candidates: dict[str, Path] = {}
        for item in rows[: idea_to_spec_workspace.DISPLAY_LIMITS["materialized_files"]]:
            if not isinstance(item, dict):
                continue
            safe_path = safe_manifest_path(item.get("path"))
            materialized_id = item.get("materialized_id")
            if (
                safe_path is None
                or not safe_path.startswith(required_prefix)
                or not isinstance(materialized_id, str)
                or not materialized_id
            ):
                continue
            posix_path = PurePosixPath(safe_path)
            if (
                posix_path.suffix not in {".yaml", ".yml"}
                or posix_path.stem != materialized_id
                or posix_path.parent.name
                not in {
                    "materialized_candidate_specs",
                    "repaired_materialized_candidate_specs",
                }
            ):
                continue
            relative_path = safe_path.removeprefix(required_prefix)
            path = self.runs_dir / Path(*PurePosixPath(relative_path).parts)
            try:
                resolved = path.resolve(strict=True)
                resolved.relative_to(allowed_root)
            except (OSError, ValueError):
                continue
            if path.is_file() and not path.is_symlink():
                candidates[safe_path] = path
        return sorted(candidates.items())

    def _local_reviewable_candidate_files(self) -> list[tuple[str, Path]]:
        status, workspace = self.read_idea_to_spec_workspace()
        materialization = workspace.get("materialization")
        if (
            status != HTTPStatus.OK
            or not isinstance(materialization, dict)
            or materialization.get("available") is not True
            or materialization.get("review_contract_trusted") is not True
            or materialization.get("canonical_mutations_allowed") is not False
            or materialization.get("tracked_artifacts_written") is not False
        ):
            return []
        return self._resolve_reviewable_candidate_files(materialization.get("files"))

    def _local_artifact_roots(self) -> list[Path]:
        roots: list[Path] = []
        if self.specgraph_dir is not None:
            roots.append(self.specgraph_dir)
        if self.runs_dir is not None:
            roots.append(self.runs_dir.parent)
        if (
            self.spec_nodes_dir is not None
            and self.spec_nodes_dir.name == "nodes"
            and self.spec_nodes_dir.parent.name == "specs"
        ):
            roots.append(self.spec_nodes_dir.parent.parent)
        return list(dict.fromkeys(roots))

    def _local_public_manifest(
        self,
        *,
        workspace_id: str | None = None,
    ) -> tuple[Path, dict[str, Any]] | None:
        for root in self._local_artifact_roots():
            paths = (
                (
                    root
                    / "dist"
                    / "specgraph-public"
                    / "workspaces"
                    / workspace_id
                    / "artifact_manifest.json",
                )
                if workspace_id is not None
                else ()
            ) + (
                root / "dist" / "specgraph-public" / "artifact_manifest.json",
                root / "artifact_manifest.json",
            )
            for path in paths:
                if not path.exists() or not path.is_file():
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(data, dict):
                    continue
                if data.get("artifact_kind") != "specgraph_static_artifact_manifest":
                    continue
                files = data.get("files")
                if not isinstance(files, list):
                    continue
                return path.parent, data
        return None

    def _file_artifact_map(self) -> dict[str, Path]:
        manifest = self._local_public_manifest()
        if manifest is not None:
            artifact_root, manifest_data = manifest
            artifact_map: dict[str, Path] = {}
            files = manifest_data.get("files")
            assert isinstance(files, list)
            for entry in files:
                if not isinstance(entry, dict):
                    continue
                rel = safe_manifest_path(entry.get("path"))
                if rel is None:
                    continue
                path = artifact_root / Path(*PurePosixPath(rel).parts)
                if path.exists() and path.is_file():
                    artifact_map[rel] = path
            return artifact_map

        artifact_map: dict[str, Path] = {}
        if self.runs_dir is not None and self.runs_dir.exists():
            for filename in sorted(PUBLIC_SAFE_RUN_ARTIFACT_FILENAMES):
                path = self.runs_dir / filename
                if not path.is_file():
                    continue
                artifact_map[f"runs/{filename}"] = path
        for rel, path in self._local_materialized_ir_files():
            artifact_map[rel] = path
        return artifact_map

    def _file_content_artifact_map(self) -> dict[str, Path]:
        artifact_map = self._file_artifact_map()
        for rel, path in self._local_reviewable_candidate_files():
            artifact_map[rel] = path
        return artifact_map

    def read_artifact_catalog(self) -> tuple[int, dict[str, Any]]:
        artifact_map = self._file_artifact_map()
        artifacts: list[dict[str, Any]] = []
        for rel, path in artifact_map.items():
            try:
                size_bytes = path.stat().st_size
            except OSError:
                continue
            artifacts.append(
                {
                    "path": rel,
                    "root": rel.split("/", 1)[0],
                    "label": artifact_label(rel),
                    "group": artifact_group(rel),
                    "size_bytes": size_bytes,
                }
            )
        return HTTPStatus.OK, build_artifact_catalog(
            source={
                "provider": "file",
                "read_only": True,
                "runs_dir": str(self.runs_dir) if self.runs_dir is not None else None,
                "specgraph_dir": str(self.specgraph_dir)
                if self.specgraph_dir is not None
                else None,
            },
            artifacts=artifacts,
        )

    def read_artifact_content(self, path: str) -> tuple[int, dict[str, Any]]:
        safe_path = safe_manifest_path(path)
        if safe_path is None:
            return HTTPStatus.BAD_REQUEST, {
                "error": "Invalid artifact path.",
                "reason": "invalid_artifact_path",
                "path": path,
            }
        artifact_map = self._file_content_artifact_map()
        artifact_path = artifact_map.get(safe_path)
        if artifact_path is None:
            return HTTPStatus.NOT_FOUND, {
                "error": "Artifact is not available from the configured provider.",
                "reason": "missing_artifact",
                "path": safe_path,
            }
        try:
            content = _read_regular_file(
                artifact_path,
                max_bytes=ARTIFACT_CONTENT_MAX_BYTES,
            )
        except OverflowError:
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                "error": "Artifact exceeds preview limit.",
                "reason": "artifact_too_large",
                "path": safe_path,
                "max_bytes": ARTIFACT_CONTENT_MAX_BYTES,
            }
        except OSError as exc:
            return HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "Artifact could not be read.",
                "reason": "artifact_read_failed",
                "path": safe_path,
                "detail": str(exc),
            }
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            return HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "Artifact could not be read.",
                "reason": "artifact_read_failed",
                "path": safe_path,
                "detail": str(exc),
            }
        return HTTPStatus.OK, decode_artifact_content(
            path=safe_path,
            text=text,
            source={
                "provider": "file",
                "read_only": True,
            },
        )

    def read_ontology_semantic_review_surface(self) -> tuple[int, dict[str, Any]]:
        return specgraph_surfaces.read_ontology_semantic_review_surface(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
        )

    def read_ontology_review_dashboard(self) -> tuple[int, dict[str, Any]]:
        return specgraph_surfaces.read_ontology_review_dashboard(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
        )

    def read_ontology_owner_decision_review(self) -> tuple[int, dict[str, Any]]:
        return specgraph_surfaces.read_ontology_owner_decision_review(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
        )

    def read_spec_ontology_validation_report(self) -> tuple[int, dict[str, Any]]:
        return specgraph_surfaces.read_spec_ontology_validation_report(
            spec_dir=self.spec_nodes_dir,
            runs_dir=self.runs_dir,
        )

    def read_specpm_lifecycle(self) -> tuple[HTTPStatus, dict[str, Any]]:
        specgraph_root = self.specgraph_health()
        if not source_is_readable(specgraph_root):
            return (
                HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "error": "SpecPM lifecycle source is not readable.",
                    "source": specgraph_root.to_json(),
                },
            )
        assert self.specgraph_dir is not None
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            **_build_specpm_lifecycle(self.specgraph_dir),
        }


@dataclass(frozen=True)
class ProductWorkspaceFileProvider:
    """Readonly product workspace provider over candidate idea-to-spec artifacts."""

    delegate: FileSpecGraphProvider
    workspace_id: str
    artifact_run_dir_ref: str | None = None
    pre_candidate_only: bool = False
    workspace_runs_verified: bool = False

    kind = "file-product-workspace"

    def _source(self, *, surface: str) -> dict[str, Any]:
        source = {
            "provider": self.kind,
            "workspace_id": self.workspace_id,
            "surface": surface,
            "read_only": True,
            "runs_dir": str(self.delegate.runs_dir) if self.delegate.runs_dir is not None else None,
            "specgraph_dir": str(self.delegate.specgraph_dir)
            if self.delegate.specgraph_dir is not None
            else None,
        }
        if self.artifact_run_dir_ref is not None:
            source["artifact_run_dir_ref"] = self.artifact_run_dir_ref
        return source

    def _workspace_unavailable(self, surface: str) -> tuple[HTTPStatus, dict[str, Any]]:
        return (
            HTTPStatus.NOT_FOUND,
            {
                "api_version": SPECSPACE_API_VERSION,
                "error": "Product workspace surface is not available.",
                "reason": "product_workspace_surface_unavailable",
                "workspace_id": self.workspace_id,
                "surface": surface,
                "source": self._source(surface=surface),
            },
        )

    def _workspace_artifacts(self) -> dict[str, Any]:
        artifacts = self.delegate._read_idea_to_spec_workspace_artifacts()
        if self.pre_candidate_only:
            return {
                filename: payload
                for filename, payload in artifacts.items()
                if filename in PRE_CANDIDATE_WORKSPACE_ARTIFACTS
                and self._payload_matches_workspace(payload)
            }
        if self._workspace_artifacts_match(artifacts):
            return artifacts
        return {
            filename: payload
            for filename, payload in artifacts.items()
            if filename in PRE_CANDIDATE_WORKSPACE_ARTIFACTS
            and self._payload_matches_workspace(payload)
        }

    def _payload_matches_workspace(self, payload: Any) -> bool:
        if self.workspace_id in DEFAULT_PRODUCT_WORKSPACE_IDS:
            return True
        return _json_contains_workspace_identity(
            payload,
            expected_workspace_id=self.workspace_id,
            expected_route=f"/{self.workspace_id}",
        )

    def _workspace_artifacts_match(self, artifacts: dict[str, Any]) -> bool:
        if not artifacts:
            return True
        candidate_surfaces = [
            artifacts.get(idea_to_spec_workspace.ACTIVE_IDEA_TO_SPEC_CANDIDATE_ARTIFACT),
            artifacts.get(idea_to_spec_workspace.REPAIRED_ACTIVE_IDEA_TO_SPEC_CANDIDATE_ARTIFACT),
        ]
        candidate_surfaces = [
            candidate for candidate in candidate_surfaces if isinstance(candidate, dict)
        ]
        if not candidate_surfaces:
            return self.workspace_id in DEFAULT_PRODUCT_WORKSPACE_IDS
        return any(
            idea_to_spec_workspace._candidate_matches_workspace(  # noqa: SLF001
                candidate,
                self.workspace_id,
            )
            for candidate in candidate_surfaces
        )

    def _candidate_spec_nodes(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        artifacts = self._workspace_artifacts()
        candidate_graph = artifacts.get(idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT)
        if candidate_graph is None:
            return [], [
                {
                    "file_name": f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}",
                    "message": "Candidate spec graph artifact is not available.",
                }
            ]
        return _candidate_graph_to_spec_nodes(candidate_graph), []

    def _artifact_map(self) -> dict[str, Path]:
        if self.delegate.runs_dir is None:
            return {}
        all_artifacts = self.delegate._read_idea_to_spec_workspace_artifacts()
        if self.pre_candidate_only:
            allowed_filenames = set(self._workspace_artifacts())
        elif self._workspace_artifacts_match(all_artifacts):
            allowed_filenames = set(WORKSPACE_RAW_PREVIEW_RUN_ARTIFACTS)
        else:
            allowed_filenames = set(self._workspace_artifacts())
        artifact_map: dict[str, Path] = {}
        for filename in WORKSPACE_RAW_PREVIEW_RUN_ARTIFACTS:
            if filename not in allowed_filenames:
                continue
            # Empty candidate evidence does not establish workspace ownership.
            # Only expose diagrams after resolving a binding-scoped run root.
            if filename == ONTOLOGY_DIAGRAM_ARTIFACT and not self.workspace_runs_verified:
                continue
            path = self.delegate.runs_dir / filename
            if path.exists() and path.is_file():
                prefix = self.artifact_run_dir_ref or "runs"
                artifact_map[f"{prefix}/{filename}"] = path
        return artifact_map

    def _content_artifact_map(self) -> dict[str, Path]:
        artifact_map = self._artifact_map()
        manifest_entry = self.delegate._local_public_manifest(workspace_id=self.workspace_id)
        if manifest_entry is not None:
            artifact_root, manifest = manifest_entry
            status, payload = self.read_product_workspace_decisions()
            if status == HTTPStatus.OK and payload.get("available") is True:
                declared = {
                    entry.get("path")
                    for entry in manifest.get("files", [])
                    if isinstance(entry, dict)
                }
                for item in payload["decisions"]:
                    source_ref = safe_manifest_path(item.get("source_ref"))
                    if source_ref in declared:
                        source_path = artifact_root / Path(*PurePosixPath(source_ref).parts)
                        if source_path.is_file() and not source_path.is_symlink():
                            artifact_map[source_ref] = source_path
        status, workspace = self.read_idea_to_spec_workspace()
        materialization = workspace.get("materialization")
        if (
            status != HTTPStatus.OK
            or not isinstance(materialization, dict)
            or materialization.get("available") is not True
            or materialization.get("review_contract_trusted") is not True
            or materialization.get("canonical_mutations_allowed") is not False
            or materialization.get("tracked_artifacts_written") is not False
        ):
            return artifact_map
        for rel, path in self.delegate._resolve_reviewable_candidate_files(
            materialization.get("files"),
            artifact_run_dir_ref=self.artifact_run_dir_ref,
        ):
            artifact_map[rel] = path
        return artifact_map

    def health(self) -> dict[str, Any]:
        base = self.delegate.health()
        runs = self.delegate.runs_health()
        artifacts = self._workspace_artifacts()
        candidate_graph = artifacts.get(idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT)
        if not source_is_readable(runs):
            status = "degraded"
        elif candidate_graph is None:
            status = "pending"
        else:
            status = "ok"
        return {
            **base,
            "provider": self.kind,
            "workspace_id": self.workspace_id,
            "status": status,
            "sources": {
                "runs": runs.to_json(),
                "candidate_spec_graph": {
                    "name": "candidate_spec_graph",
                    "path": str(
                        self.delegate.runs_dir
                        / idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT
                    )
                    if self.delegate.runs_dir is not None
                    else None,
                    "status": "ok" if candidate_graph is not None else "not_built",
                },
            },
        }

    def capabilities(self, handler: CapabilityContext) -> dict[str, bool]:
        return self.delegate.capabilities(handler)

    def read_spec_graph(self) -> tuple[HTTPStatus, dict[str, Any]]:
        nodes, load_errors = self._candidate_spec_nodes()
        graph = specgraph.build_spec_graph(nodes, load_errors)
        source = self._source(surface="candidate_spec_graph")
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "workspace_id": self.workspace_id,
            "spec_dir": f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}",
            "source": source,
            "graph": graph,
            "summary": graph["summary"],
        }

    def read_product_workspace_decisions(self) -> tuple[HTTPStatus, dict[str, Any]]:
        entry = self.delegate._local_public_manifest(workspace_id=self.workspace_id)
        if entry is None:
            return _decisions_unavailable(self.workspace_id)
        artifact_root, manifest = entry
        if not _manifest_declares(manifest, PRODUCT_WORKSPACE_DECISION_ARTIFACT):
            return _decisions_unavailable(self.workspace_id)
        path = artifact_root / Path(*PurePosixPath(PRODUCT_WORKSPACE_DECISION_ARTIFACT).parts)
        try:
            raw = _read_regular_file(path, max_bytes=ARTIFACT_CONTENT_MAX_BYTES)
            payload = json.loads(raw)
        except (OSError, OverflowError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _decisions_invalid(self.workspace_id, str(exc))
        expected_digest = next(
            (
                item.get("sha256")
                for item in manifest.get("files", [])
                if isinstance(item, dict)
                and item.get("path") == PRODUCT_WORKSPACE_DECISION_ARTIFACT
            ),
            None,
        )
        if (
            not isinstance(expected_digest, str)
            or hashlib.sha256(raw).hexdigest() != expected_digest
        ):
            return _decisions_invalid(
                self.workspace_id, "manifest digest is missing or does not match"
            )
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("workspace_id"), str)
            and payload["workspace_id"] != self.workspace_id
        ):
            return _decisions_unavailable(self.workspace_id)
        status, result = _validate_product_workspace_decisions(payload, self.workspace_id)
        if status == HTTPStatus.OK and result.get("available") is True:
            if any(
                not _manifest_declares(manifest, item["source_ref"])
                or _manifest_digest(manifest, item["source_ref"]) != item["source_sha256"]
                or not self._local_decision_source_matches(
                    artifact_root,
                    item["source_ref"],
                    item["source_sha256"],
                )
                for item in result["decisions"]
            ):
                return _decisions_invalid(
                    self.workspace_id,
                    "a source_ref is undeclared or its source bytes do not match the digest",
                )
        return status, result

    @staticmethod
    def _local_decision_source_matches(
        artifact_root: Path,
        source_ref: str,
        expected_digest: str,
    ) -> bool:
        source_path = artifact_root / Path(*PurePosixPath(source_ref).parts)
        try:
            raw = _read_regular_file(source_path, max_bytes=ARTIFACT_CONTENT_MAX_BYTES)
        except (OSError, OverflowError):
            return False
        return hashlib.sha256(raw).hexdigest() == expected_digest

    def read_spec_node(self, node_id: str) -> tuple[HTTPStatus, dict[str, Any]]:
        nodes, _ = self._candidate_spec_nodes()
        detail = specgraph.get_spec_node_detail(nodes, node_id)
        if detail is None:
            return HTTPStatus.NOT_FOUND, {
                "error": f"Candidate spec node '{node_id}' not found",
                "workspace_id": self.workspace_id,
            }
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "workspace_id": self.workspace_id,
            "node_id": node_id,
            "data": detail,
        }

    def read_spec_markdown(
        self,
        root_id: str,
        options: spec_compile.CompileOptions,
    ) -> tuple[HTTPStatus, dict[str, Any]]:
        nodes, load_errors = self._candidate_spec_nodes()
        return build_spec_markdown_response(
            nodes=nodes,
            load_errors=load_errors,
            root_id=root_id,
            options=options,
            source=self._source(surface="candidate_spec_markdown"),
        )

    def compile_spec_markdown(
        self,
        handler: CapabilityContext,
        root_id: str,
        options: spec_compile.CompileOptions,
        *,
        scope: str,
    ) -> tuple[int, dict[str, Any]]:
        return compile_spec_markdown_with_provider(self, handler, root_id, options, scope=scope)

    def read_recent_runs(
        self,
        *,
        limit: int,
        since_iso: str | None,
    ) -> tuple[int, dict[str, Any]]:
        _ = (limit, since_iso)
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "workspace_id": self.workspace_id,
            "runs": [],
            "entry_count": 0,
            "source": self._source(surface="recent_runs"),
        }

    def read_spec_activity(
        self,
        *,
        limit_raw: str | None,
        since_raw: str | None,
    ) -> tuple[int, dict[str, Any]]:
        _ = (limit_raw, since_raw)
        return HTTPStatus.OK, _empty_spec_activity_feed(
            source=self._source(surface="spec_activity")
        )

    def read_implementation_work_index(
        self,
        *,
        limit_raw: str | None,
    ) -> tuple[int, dict[str, Any]]:
        _ = limit_raw
        return HTTPStatus.OK, _empty_implementation_work_index(
            source=self._source(surface="implementation_work")
        )

    def read_proposal_spec_trace_index(self) -> tuple[int, dict[str, Any]]:
        return HTTPStatus.OK, _empty_proposal_spec_trace_index(
            source=self._source(surface="proposal_spec_trace")
        )

    def read_proposals(self) -> tuple[int, dict[str, Any]]:
        return proposals.read_file_proposal_index(runs_dir=None, specgraph_dir=None)

    def read_practical_ontology(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("practical_ontology")

    def read_ontology_workbench(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_workbench")

    def read_idea_to_spec_workspace(self) -> tuple[int, dict[str, Any]]:
        return HTTPStatus.OK, idea_to_spec_workspace.build_idea_to_spec_workspace(
            artifacts=self._workspace_artifacts(),
            source=self._source(surface="idea_to_spec_workspace"),
        )

    def read_metrics(self) -> tuple[int, dict[str, Any]]:
        return metrics.read_file_metrics_index(runs_dir=None)

    def read_agent_surfaces(self) -> tuple[int, dict[str, Any]]:
        return agent_surfaces.read_file_agent_surface_index(runs_dir=None)

    def read_artifact_catalog(self) -> tuple[int, dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for rel, path in self._artifact_map().items():
            try:
                size_bytes = path.stat().st_size
                sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
            artifacts.append(
                {
                    "path": rel,
                    "root": "runs",
                    "label": artifact_label(rel),
                    "group": "product_workspace",
                    "size_bytes": size_bytes,
                    "sha256": sha256,
                }
            )
        return HTTPStatus.OK, build_artifact_catalog(
            source=self._source(surface="artifact_catalog"),
            artifacts=artifacts,
        )

    def read_artifact_content(self, path: str) -> tuple[int, dict[str, Any]]:
        safe_path = safe_manifest_path(path)
        if safe_path is None:
            return HTTPStatus.BAD_REQUEST, {
                "error": "Invalid artifact path.",
                "reason": "invalid_artifact_path",
                "path": path,
            }
        decision_source_digest: str | None = None
        if safe_path.startswith("specs/"):
            decisions_status, decisions_payload = self.read_product_workspace_decisions()
            if decisions_status != HTTPStatus.OK:
                return decisions_status, decisions_payload
            decision_source_digest = next(
                (
                    item["source_sha256"]
                    for item in decisions_payload.get("decisions", [])
                    if item.get("source_ref") == safe_path
                ),
                None,
            )
        artifact_path = self._content_artifact_map().get(safe_path)
        if artifact_path is None:
            return HTTPStatus.NOT_FOUND, {
                "error": "Artifact is not available from the product workspace.",
                "reason": "missing_product_workspace_artifact",
                "path": safe_path,
                "workspace_id": self.workspace_id,
            }
        try:
            content = _read_regular_file(
                artifact_path,
                max_bytes=ARTIFACT_CONTENT_MAX_BYTES,
            )
        except OverflowError:
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                "error": "Artifact exceeds preview limit.",
                "reason": "artifact_too_large",
                "path": safe_path,
                "max_bytes": ARTIFACT_CONTENT_MAX_BYTES,
            }
        except OSError as exc:
            return HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "Artifact could not be read.",
                "reason": "artifact_read_failed",
                "path": safe_path,
                "detail": str(exc),
            }
        if (
            decision_source_digest is not None
            and hashlib.sha256(content).hexdigest() != decision_source_digest
        ):
            return _decisions_invalid(
                self.workspace_id,
                "Decision source bytes changed before the source preview was read",
            )
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            return HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "Artifact could not be read.",
                "reason": "artifact_read_failed",
                "path": safe_path,
                "detail": str(exc),
            }
        return HTTPStatus.OK, decode_artifact_content(
            path=safe_path,
            text=text,
            source=self._source(surface="artifact_content"),
        )

    def read_ontology_semantic_review_surface(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_semantic_review")

    def read_ontology_review_dashboard(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_review_dashboard")

    def read_ontology_owner_decision_review(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_owner_decision_review")

    def read_spec_ontology_validation_report(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_compliance_review")

    def read_specpm_lifecycle(self) -> tuple[HTTPStatus, dict[str, Any]]:
        return self._workspace_unavailable("specpm_lifecycle")


@dataclass
class HttpArtifactCache:
    manifest: dict[str, Any] | None = None
    manifest_loaded_at: float = 0.0
    text_by_path: dict[str, tuple[float, str]] | None = None
    lock: RLock = field(default_factory=RLock, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.text_by_path is None:
            self.text_by_path = {}


@dataclass(frozen=True)
class HttpSpecGraphProvider:
    """Readonly HTTP-backed provider over a static SpecGraph artifact site."""

    base_url: str
    cache: HttpArtifactCache
    cache_ttl_seconds: int = HTTP_ARTIFACT_CACHE_TTL_SECONDS

    kind = "http"

    @property
    def normalized_base_url(self) -> str:
        return self.base_url.rstrip("/")

    @property
    def manifest_url(self) -> str:
        return f"{self.normalized_base_url}/artifact_manifest.json"

    def _artifact_url(self, path: str) -> str:
        return f"{self.normalized_base_url}/{quote(path, safe='/-._~')}"

    def _manifest_error(self, detail: str) -> dict[str, Any]:
        return {
            "error": "SpecGraph artifact manifest is not readable.",
            "source": SourceHealth(
                name="artifact_manifest",
                path=self.manifest_url,
                status="unreadable",
                detail=detail,
            ).to_json(),
        }

    def _read_manifest(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        now = time.time()
        with self.cache.lock:
            if (
                self.cache.manifest is not None
                and now - self.cache.manifest_loaded_at <= self.cache_ttl_seconds
            ):
                return self.cache.manifest, None

        status, text, error = http_get_text(self.manifest_url)
        if error is not None:
            return None, self._manifest_error(error["detail"])
        if status != HTTPStatus.OK or text is None:
            return None, self._manifest_error(f"manifest returned HTTP {int(status)}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, self._manifest_error(f"manifest is not valid JSON: {exc}")
        if not isinstance(data, dict):
            return None, self._manifest_error("manifest JSON root is not an object")
        if data.get("artifact_kind") != "specgraph_static_artifact_manifest":
            return None, self._manifest_error(
                "manifest artifact_kind is not specgraph_static_artifact_manifest"
            )

        with self.cache.lock:
            self.cache.manifest = data
            self.cache.manifest_loaded_at = now
        return data, None

    def _manifest_files(self, manifest: dict[str, Any]) -> list[dict[str, Any]]:
        files = manifest.get("files")
        if not isinstance(files, list):
            return []
        return [
            entry
            for entry in files
            if isinstance(entry, dict) and safe_manifest_path(entry.get("path"))
        ]

    def _paths_for(
        self, manifest: dict[str, Any], *, prefix: str, suffix: str | None = None
    ) -> list[str]:
        paths: list[str] = []
        for entry in self._manifest_files(manifest):
            path = safe_manifest_path(entry.get("path"))
            if path is None or not path.startswith(prefix):
                continue
            if suffix is not None and not path.endswith(suffix):
                continue
            paths.append(path)
        return sorted(paths)

    def _manifest_path_set(self, manifest: dict[str, Any]) -> set[str]:
        return {entry_path for entry_path in self._paths_for(manifest, prefix="")}

    def _has_artifact(
        self,
        manifest: dict[str, Any],
        path: str,
        *,
        manifest_paths: set[str] | None = None,
    ) -> bool:
        if safe_manifest_path(path) is None:
            return False
        return path in (
            manifest_paths if manifest_paths is not None else self._manifest_path_set(manifest)
        )

    def _read_artifact_text(
        self,
        path: str,
        *,
        refresh: bool = False,
    ) -> tuple[int, str | None, dict[str, Any] | None]:
        if safe_manifest_path(path) is None:
            return HTTPStatus.BAD_REQUEST, None, {"error": "Invalid artifact path.", "path": path}

        now = time.time()
        with self.cache.lock:
            prune_expired_text_cache(
                self.cache,
                now=now,
                ttl_seconds=self.cache_ttl_seconds,
            )
            cached = (
                self.cache.text_by_path.get(path) if self.cache.text_by_path is not None else None
            )
        if not refresh and cached is not None and now - cached[0] <= self.cache_ttl_seconds:
            return HTTPStatus.OK, cached[1], None

        url = self._artifact_url(path)
        status, text, error = http_get_text(url)
        if error is not None:
            return (
                status,
                None,
                {"error": f"{path} could not be read.", "detail": error["detail"], "path": url},
            )
        if text is None:
            return status, None, {"error": f"{path} could not be read.", "path": url}
        with self.cache.lock:
            if self.cache.text_by_path is not None:
                self.cache.text_by_path[path] = (now, text)
        return status, text, None

    def _read_artifact_prefix(self, path: str) -> tuple[int, str | None, dict[str, Any] | None]:
        if safe_manifest_path(path) is None:
            return HTTPStatus.BAD_REQUEST, None, {"error": "Invalid artifact path.", "path": path}

        url = self._artifact_url(path)
        status, text, error = http_get_text(
            url,
            max_bytes=HTTP_ARTIFACT_PREFIX_BYTES,
            range_bytes=HTTP_ARTIFACT_PREFIX_BYTES,
            allow_truncated=True,
        )
        if error is not None:
            return (
                status,
                None,
                {"error": f"{path} could not be read.", "detail": error["detail"], "path": url},
            )
        return status, text, None

    def _read_json_artifact(self, filename: str, *, build_hint: str) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        path = f"runs/{filename}"
        if not self._has_artifact(manifest, path):
            return HTTPStatus.NOT_FOUND, {
                "error": f"{filename} not found. Run {build_hint} first.",
                "reason": "missing_artifact",
                "artifact": path,
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
            }

        status, text, error = self._read_artifact_text(path)
        if error is not None:
            error.setdefault("reason", "artifact_fetch_failed")
            error.setdefault("artifact", path)
            return status, error
        assert text is not None
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return HTTPStatus.UNPROCESSABLE_ENTITY, {
                "error": f"{filename} is not valid JSON",
                "reason": "invalid_json",
                "artifact": path,
                "path": self._artifact_url(path),
                "detail": str(exc),
            }
        return HTTPStatus.OK, http_envelope(self._artifact_url(path), manifest, data)

    def health(self) -> dict[str, Any]:
        manifest, error = self._read_manifest()
        if error is not None:
            return {
                "api_version": SPECSPACE_API_VERSION,
                "deployment": deployment_metadata(),
                "provider": self.kind,
                "read_only": True,
                "status": "unavailable",
                "sources": {
                    "artifact_manifest": error["source"],
                    "spec_nodes": SourceHealth(
                        name="spec_nodes", path=None, status="not_configured"
                    ).to_json(),
                    "runs": SourceHealth(name="runs", path=None, status="not_configured").to_json(),
                },
            }
        assert manifest is not None
        spec_paths = self._paths_for(manifest, prefix="specs/nodes/", suffix=".yaml")
        run_paths = self._paths_for(manifest, prefix="runs/", suffix=".json")
        status = "ok" if spec_paths else "unavailable"
        return {
            "api_version": SPECSPACE_API_VERSION,
            "deployment": deployment_metadata(),
            "provider": self.kind,
            "read_only": True,
            "status": status,
            "artifact_base_url": self.normalized_base_url,
            "generated_at": manifest.get("generated_at"),
            "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            "sources": {
                "artifact_manifest": SourceHealth(
                    name="artifact_manifest",
                    path=self.manifest_url,
                    status="ok",
                    item_count=len(self._manifest_files(manifest)),
                ).to_json(),
                "spec_nodes": SourceHealth(
                    name="spec_nodes",
                    path=f"{self.normalized_base_url}/specs/nodes",
                    status="ok" if spec_paths else "empty",
                    item_count=len(spec_paths),
                ).to_json(),
                "runs": SourceHealth(
                    name="runs",
                    path=f"{self.normalized_base_url}/runs",
                    status="ok" if run_paths else "empty",
                    item_count=len(run_paths),
                ).to_json(),
            },
        }

    def read_product_workspace_decisions(self) -> tuple[HTTPStatus, dict[str, Any]]:
        return _decisions_unavailable(BOOTSTRAP_WORKSPACE_ID)

    def capabilities(self, handler: CapabilityContext) -> dict[str, bool]:
        capabilities = capabilities_api.build_capabilities(handler)
        manifest, _ = self._read_manifest()
        if manifest is None:
            return capabilities
        run_paths = set(self._paths_for(manifest, prefix="runs/", suffix=".json"))
        capabilities.update(
            {
                "spec_graph": bool(
                    self._paths_for(manifest, prefix="specs/nodes/", suffix=".yaml")
                ),
                "spec_markdown_export": bool(
                    self._paths_for(manifest, prefix="specs/nodes/", suffix=".yaml")
                ),
                "spec_compile": False,
                "graph_dashboard": "runs/graph_dashboard.json" in run_paths,
                "spec_overlay": any(
                    path in run_paths
                    for path in (
                        "runs/graph_health_overlay.json",
                        "runs/spec_trace_projection.json",
                        "runs/evidence_plane_overlay.json",
                    )
                ),
                "specpm_preview": False,
                "exploration_preview": False,
                "exploration_surfaces": False,
                "exploration_preview_build": False,
                "viewer_surfaces_build": False,
            }
        )
        return capabilities

    def _load_spec_node_path(
        self, path: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        file_name = PurePosixPath(path).name
        status, text, error = self._read_artifact_text(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            return None, {
                "file_name": file_name,
                "message": error["detail"] if error is not None else f"HTTP {int(status)}",
            }
        try:
            raw = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            return None, {
                "file_name": file_name,
                "message": f"YAML parse error: {exc}",
            }
        if not isinstance(raw, dict):
            return None, {
                "file_name": file_name,
                "message": "YAML root is not a mapping — skipping.",
            }
        raw["_file_name"] = file_name
        return raw, None

    def _load_spec_nodes(
        self, manifest: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        nodes: list[dict[str, Any]] = []
        load_errors: list[dict[str, Any]] = []
        paths = self._paths_for(manifest, prefix="specs/nodes/", suffix=".yaml")
        max_workers = min(12, max(1, len(paths)))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            for raw, error in executor.map(self._load_spec_node_path, paths):
                if error is not None:
                    load_errors.append(error)
                    continue
                if raw is not None:
                    nodes.append(raw)
        return nodes, load_errors

    def read_spec_graph(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        nodes, load_errors = self._load_spec_nodes(manifest)
        graph = specgraph.build_spec_graph(nodes, load_errors)
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "spec_dir": f"{self.normalized_base_url}/specs/nodes",
            "artifact_base_url": self.normalized_base_url,
            "manifest": {
                "generated_at": manifest.get("generated_at"),
                "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            },
            "graph": graph,
            "summary": graph["summary"],
        }

    def read_spec_node(self, node_id: str) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        node_path = next(
            (
                path
                for path in self._paths_for(manifest, prefix="specs/nodes/", suffix=".yaml")
                if PurePosixPath(path).stem == node_id
            ),
            None,
        )
        if node_path is not None:
            raw, error = self._load_spec_node_path(node_path)
            if error is not None:
                return HTTPStatus.SERVICE_UNAVAILABLE, {
                    "error": error["message"],
                    "file_name": error["file_name"],
                }
            if raw is not None and raw.get("id") == node_id:
                return HTTPStatus.OK, {
                    "api_version": SPECSPACE_API_VERSION,
                    "node_id": node_id,
                    "data": {key: value for key, value in raw.items() if not key.startswith("_")},
                }

        nodes, _ = self._load_spec_nodes(manifest)
        detail = specgraph.get_spec_node_detail(nodes, node_id)
        if detail is None:
            return HTTPStatus.NOT_FOUND, {"error": f"Spec node '{node_id}' not found"}
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "node_id": node_id,
            "data": detail,
        }

    def read_spec_markdown(
        self, root_id: str, options: spec_compile.CompileOptions
    ) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        nodes, load_errors = self._load_spec_nodes(manifest)
        return build_spec_markdown_response(
            nodes=nodes,
            load_errors=load_errors,
            root_id=root_id,
            options=options,
            source={
                "provider": "http",
                "read_only": True,
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
                "generated_at": manifest.get("generated_at"),
                "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            },
        )

    def compile_spec_markdown(
        self,
        handler: CapabilityContext,
        root_id: str,
        options: spec_compile.CompileOptions,
        *,
        scope: str,
    ) -> tuple[int, dict[str, Any]]:
        return compile_spec_markdown_with_provider(self, handler, root_id, options, scope=scope)

    def read_recent_runs(self, *, limit: int, since_iso: str | None) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        candidates: list[tuple[str, str, str, str]] = []
        for path in self._paths_for(manifest, prefix="runs/", suffix=".json"):
            name = PurePosixPath(path).name
            match = specgraph_surfaces.RUN_FILENAME_RE.match(name)
            if not match:
                continue
            ts_iso = specgraph_surfaces.parse_iso_compact(match.group("ts"))
            if since_iso is not None and ts_iso <= since_iso:
                continue
            candidates.append((ts_iso, name.removesuffix(".json"), match.group("spec_id"), path))
        candidates.sort(key=lambda candidate: (candidate[0], candidate[1]), reverse=True)

        events: list[dict[str, Any]] = []
        for ts_iso, run_id, spec_id, path in candidates[:limit]:
            _, text, _ = self._read_artifact_prefix(path)
            meta = harvest_run_meta_text(text or "")
            events.append(
                {
                    "run_id": run_id,
                    "ts": ts_iso,
                    "spec_id": spec_id,
                    "title": meta.get("title"),
                    "run_kind": meta.get("run_kind"),
                    "completion_status": meta.get("completion_status"),
                    "duration_sec": meta.get("duration_sec"),
                    "execution_profile": meta.get("execution_profile"),
                    "child_model": meta.get("child_model"),
                }
            )
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "events": events,
            "total": len(events),
        }

    def read_spec_activity(
        self, *, limit_raw: str | None, since_raw: str | None
    ) -> tuple[int, dict[str, Any]]:
        status, payload = self._read_json_artifact(
            "spec_activity_feed.json",
            build_hint="`make spec-activity` in SpecGraph",
        )
        if status != HTTPStatus.OK:
            return status, payload
        data = payload.get("data")
        if isinstance(data, dict):
            entries = data.get("entries") or []
            if isinstance(entries, list):
                try:
                    limit: int | None = int(limit_raw) if limit_raw is not None else None
                except (TypeError, ValueError):
                    limit = 50
                if limit is not None:
                    limit = max(1, min(limit, 1000))
                since_iso = since_raw if isinstance(since_raw, str) and since_raw else None
                if since_iso is not None:
                    entries = [
                        entry
                        for entry in entries
                        if isinstance(entry, dict)
                        and isinstance(entry.get("occurred_at"), str)
                        and entry["occurred_at"] > since_iso
                    ]
                if limit is not None:
                    entries = entries[:limit]
                payload = {
                    **payload,
                    "data": {**data, "entries": entries, "entry_count": len(entries)},
                }
        return status, payload

    def read_implementation_work_index(
        self, *, limit_raw: str | None
    ) -> tuple[int, dict[str, Any]]:
        status, payload = self._read_json_artifact(
            "implementation_work_index.json",
            build_hint="`make viewer-surfaces` in SpecGraph",
        )
        if status != HTTPStatus.OK:
            return status, payload
        data = payload.get("data")
        if isinstance(data, dict):
            entries = data.get("entries") or []
            if isinstance(entries, list):
                try:
                    limit: int | None = int(limit_raw) if limit_raw is not None else 50
                except (TypeError, ValueError):
                    limit = 50
                if limit is not None:
                    limit = max(1, min(limit, 1000))
                    entries = entries[:limit]
                    payload = {
                        **payload,
                        "data": {**data, "entries": entries, "entry_count": len(entries)},
                    }
        return status, payload

    def read_proposal_spec_trace_index(self) -> tuple[int, dict[str, Any]]:
        return self._read_json_artifact(
            "proposal_spec_trace_index.json",
            build_hint="`make viewer-surfaces` in SpecGraph",
        )

    def _read_optional_proposal_artifact(
        self,
        manifest: dict[str, Any],
        name: str,
        filename: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        path = f"runs/{filename}"
        if not self._has_artifact(manifest, path):
            return proposals.empty_source(
                name,
                filename,
                reason="missing_artifact",
                path=f"{self.normalized_base_url}/{path}",
            ), None

        status, text, error = self._read_artifact_text(path)
        url = self._artifact_url(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            detail = error["detail"] if error is not None else f"HTTP {int(status)}"
            return {
                "available": False,
                "artifact": path,
                "path": url,
                "entry_count": 0,
                "reason": "artifact_fetch_failed",
                "detail": detail,
            }, None

        data, source_error = proposals.decode_json_artifact_text(
            text,
            artifact=path,
            path=url,
        )
        if source_error is not None:
            return source_error, None
        assert data is not None
        artifact = http_envelope(url, manifest, data)
        return proposals.artifact_source(name, filename, artifact), artifact

    def _collect_http_proposal_markdown(self, manifest: dict[str, Any]) -> dict[str, Any]:
        paths = self._paths_for(manifest, prefix="docs/proposals/", suffix=".md")
        if not paths:
            return {
                "available": False,
                "path": f"{self.normalized_base_url}/docs/proposals",
                "entry_count": 0,
                "entries": [],
                "reason": "proposals_dir_missing",
            }

        entries: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for path in paths:
            status, text, error = self._read_artifact_text(path)
            if error is not None or status != HTTPStatus.OK or text is None:
                errors.append(
                    {
                        "file_name": PurePosixPath(path).name,
                        "error": error["detail"] if error is not None else f"HTTP {int(status)}",
                    }
                )
                continue
            file_name = PurePosixPath(path).name
            entries.append(
                {
                    "proposal_id": PurePosixPath(path).stem.split("_", 1)[0],
                    "title": proposals.extract_proposal_title(text, PurePosixPath(path).stem),
                    "status": proposals.extract_proposal_status(text) or "Unknown",
                    "content_excerpt": proposals.extract_proposal_excerpt(text),
                    "content_preview": proposals.extract_proposal_excerpt(text, max_length=1200),
                    "content_body": text,
                    "file_name": file_name,
                    "relative_path": path,
                    "path": self._artifact_url(path),
                }
            )

        return {
            "available": True,
            "path": f"{self.normalized_base_url}/docs/proposals",
            "entry_count": len(entries),
            "entries": entries,
            "errors": errors,
        }

    def read_proposals(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None

        sources: dict[str, dict[str, Any]] = {}
        artifacts: dict[str, dict[str, Any] | None] = {}
        for name, filename in proposals.PROPOSAL_ARTIFACTS.items():
            source, artifact = self._read_optional_proposal_artifact(manifest, name, filename)
            sources[name] = source
            artifacts[name] = artifact

        return HTTPStatus.OK, proposals.build_proposal_index(
            artifacts=artifacts,
            sources=sources,
            markdown=self._collect_http_proposal_markdown(manifest),
            source={
                "provider": "http",
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
            },
        )

    def _read_optional_runs_json_data(
        self,
        manifest: dict[str, Any],
        filename: str,
    ) -> dict[str, Any] | None:
        path = f"runs/{filename}"
        if not self._has_artifact(manifest, path):
            return None
        status, text, error = self._read_artifact_text(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def _read_http_normalized_ir(
        self,
        manifest: dict[str, Any],
        package_index: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not package_index:
            return None
        packages = package_index.get("packages")
        package = (
            packages[0]
            if isinstance(packages, list) and packages and isinstance(packages[0], dict)
            else None
        )
        if not package:
            return None
        raw_path = package.get("materialized_ir")
        path = safe_manifest_path(raw_path)
        if path is None or not self._has_artifact(manifest, path):
            return None
        status, text, error = self._read_artifact_text(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def _read_practical_ontology_artifacts(self, manifest: dict[str, Any]) -> dict[str, Any]:
        filenames = (
            practical_ontology.PACKAGE_INDEX_ARTIFACT,
            practical_ontology.BINDING_PREVIEW_ARTIFACT,
            practical_ontology.GAP_INDEX_ARTIFACT,
            practical_ontology.COMPATIBILITY_DIFF_PREVIEW_ARTIFACT,
            practical_ontology.GOVERNANCE_EVIDENCE_INDEX_ARTIFACT,
        )
        artifacts = {
            filename: payload
            for filename in filenames
            if (payload := self._read_optional_runs_json_data(manifest, filename)) is not None
        }
        normalized_ir = self._read_http_normalized_ir(
            manifest,
            artifacts.get(practical_ontology.PACKAGE_INDEX_ARTIFACT),
        )
        if normalized_ir is not None:
            artifacts[practical_ontology.NORMALIZED_IR_ARTIFACT_KEY] = normalized_ir
        return artifacts

    def read_practical_ontology(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        curated_seed_source_ref = (
            practical_ontology.CURATED_SOURCE_REF
            if self._has_artifact(manifest, "specs/nodes/SG-SPEC-0001.yaml")
            else practical_ontology.CONCEPTUAL_CURATED_SOURCE_REF
        )
        return HTTPStatus.OK, practical_ontology.build_practical_ontology(
            nodes=[],
            load_errors=[],
            proposal_markdown={"entry_count": 0},
            source={
                "provider": "http",
                "read_only": True,
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
                "generated_at": manifest.get("generated_at"),
                "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
                "curated_seed_source_ref": curated_seed_source_ref,
            },
            ontology_artifacts=self._read_practical_ontology_artifacts(manifest),
        )

    def _read_ontology_workbench_artifacts(self, manifest: dict[str, Any]) -> dict[str, Any]:
        artifacts = self._read_practical_ontology_artifacts(manifest)
        for filename in ontology_workbench.ADDITIONAL_RUN_ARTIFACTS:
            if filename in artifacts:
                continue
            payload = self._read_optional_runs_json_data(manifest, filename)
            if payload is None:
                continue
            validated = _validated_ontology_workbench_artifact(filename, payload)
            if validated is not None:
                artifacts[filename] = validated
        return artifacts

    def read_ontology_workbench(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        status, practical_payload = self.read_practical_ontology()
        if status != HTTPStatus.OK:
            return status, practical_payload
        return HTTPStatus.OK, ontology_workbench.build_ontology_workbench(
            practical=practical_payload,
            artifacts=self._read_ontology_workbench_artifacts(manifest),
            source={
                "provider": "http",
                "read_only": True,
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
                "generated_at": manifest.get("generated_at"),
                "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            },
        )

    def _read_idea_to_spec_workspace_artifacts(
        self,
        manifest: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            filename: payload
            for filename in idea_to_spec_workspace.WORKSPACE_RUN_ARTIFACTS
            if (payload := self._read_optional_runs_json_data(manifest, filename)) is not None
        }

    def read_idea_to_spec_workspace(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        return HTTPStatus.OK, idea_to_spec_workspace.build_idea_to_spec_workspace(
            artifacts=self._read_idea_to_spec_workspace_artifacts(manifest),
            source={
                "provider": "http",
                "read_only": True,
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
                "generated_at": manifest.get("generated_at"),
                "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            },
        )

    def _read_optional_metrics_artifact(
        self,
        manifest: dict[str, Any],
        name: str,
        filename: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        path = f"runs/{filename}"
        if not self._has_artifact(manifest, path):
            return metrics.empty_source(
                name,
                filename,
                reason="missing_artifact",
                path=f"{self.normalized_base_url}/{path}",
            ), None

        status, text, error = self._read_artifact_text(path)
        url = self._artifact_url(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            detail = error["detail"] if error is not None else f"HTTP {int(status)}"
            return {
                "available": False,
                "artifact": path,
                "path": url,
                "entry_count": 0,
                "reason": "artifact_fetch_failed",
                "detail": detail,
            }, None

        data, source_error = metrics.decode_json_artifact_text(
            text,
            artifact=path,
            path=url,
        )
        if source_error is not None:
            return source_error, None
        assert data is not None
        artifact = http_envelope(url, manifest, data)
        return metrics.artifact_source(name, filename, artifact), artifact

    def read_metrics(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None

        sources: dict[str, dict[str, Any]] = {}
        artifacts: dict[str, dict[str, Any] | None] = {}
        for name, filename in metrics.METRICS_ARTIFACTS.items():
            source, artifact = self._read_optional_metrics_artifact(manifest, name, filename)
            sources[name] = source
            artifacts[name] = artifact

        return HTTPStatus.OK, metrics.build_metrics_index(
            artifacts=artifacts,
            sources=sources,
            source={
                "provider": "http",
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
            },
        )

    def _read_optional_agent_surface_artifact(
        self,
        manifest: dict[str, Any],
        name: str,
        filename: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        path = f"runs/{filename}"
        if not self._has_artifact(manifest, path):
            return agent_surfaces.empty_source(
                name,
                filename,
                reason="missing_artifact",
                path=f"{self.normalized_base_url}/{path}",
            ), None

        status, text, error = self._read_artifact_text(path)
        url = self._artifact_url(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            detail = error["detail"] if error is not None else f"HTTP {int(status)}"
            return {
                "available": False,
                "artifact": path,
                "path": url,
                "entry_count": 0,
                "reason": "artifact_fetch_failed",
                "detail": detail,
            }, None

        data, source_error = agent_surfaces.decode_json_artifact_text(
            text,
            artifact=path,
            path=url,
        )
        if source_error is not None:
            return source_error, None
        assert data is not None
        artifact = http_envelope(url, manifest, data)
        return agent_surfaces.artifact_source(name, filename, artifact), artifact

    def _read_optional_agent_runtime_evidence_detail(
        self,
        manifest: dict[str, Any],
        ref: str,
        *,
        manifest_paths: set[str] | None = None,
    ) -> dict[str, Any]:
        safe_ref = agent_surfaces.safe_runtime_evidence_detail_ref(ref)
        if safe_ref is None:
            return agent_surfaces.runtime_evidence_detail_unavailable(
                "unsafe_evidence_ref",
                "Runtime evidence detail refs must be repo-relative paths under runs/agent_runtime_enforcement_evidence/.",
            )
        if not self._has_artifact(manifest, safe_ref, manifest_paths=manifest_paths):
            return agent_surfaces.runtime_evidence_detail_unavailable(
                "missing_detail_artifact",
                f"{safe_ref} is not available.",
            )
        status, text, error = self._read_artifact_text(safe_ref)
        if error is not None or status != HTTPStatus.OK or text is None:
            detail = error["detail"] if error is not None else f"HTTP {int(status)}"
            return agent_surfaces.runtime_evidence_detail_unavailable(
                "invalid_detail_artifact",
                detail,
            )
        data, source_error = agent_surfaces.decode_json_artifact_text(
            text,
            artifact=safe_ref,
            path=self._artifact_url(safe_ref),
        )
        if source_error is not None or data is None:
            return agent_surfaces.runtime_evidence_detail_unavailable(
                "invalid_detail_artifact",
                str(
                    (source_error or {}).get("detail")
                    or (source_error or {}).get("reason")
                    or "Invalid JSON."
                ),
            )
        return agent_surfaces.runtime_evidence_detail_from_data(data)

    def read_agent_surfaces(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None

        sources: dict[str, dict[str, Any]] = {}
        artifacts: dict[str, dict[str, Any] | None] = {}
        for name, filename in agent_surfaces.AGENT_SURFACE_ARTIFACTS.items():
            source, artifact = self._read_optional_agent_surface_artifact(manifest, name, filename)
            sources[name] = source
            artifacts[name] = artifact
        runtime_evidence_entries = agent_surfaces._list_of_dicts(
            agent_surfaces._artifact_data(artifacts, "runtime_evidence").get("entries")
        )
        manifest_paths = self._manifest_path_set(manifest)
        runtime_evidence_details = {
            ref: self._read_optional_agent_runtime_evidence_detail(
                manifest,
                ref,
                manifest_paths=manifest_paths,
            )
            for ref in agent_surfaces.runtime_evidence_detail_refs(runtime_evidence_entries)
        }

        return HTTPStatus.OK, agent_surfaces.build_agent_surface_index(
            artifacts=artifacts,
            sources=sources,
            source={
                "provider": "http",
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
            },
            runtime_evidence_details=runtime_evidence_details,
        )

    def _http_materialized_ir_refs(self, manifest: dict[str, Any]) -> set[str]:
        package_index = self._read_optional_runs_json_data(
            manifest,
            practical_ontology.PACKAGE_INDEX_ARTIFACT,
        )
        if not package_index:
            return set()
        packages = package_index.get("packages")
        if not isinstance(packages, list):
            return set()
        refs: set[str] = set()
        for package in packages:
            if not isinstance(package, dict):
                continue
            path = safe_manifest_path(package.get("materialized_ir"))
            if path is not None:
                refs.add(path)
        return refs

    def read_artifact_catalog(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        materialized_ir_refs = self._http_materialized_ir_refs(manifest)
        artifacts: list[dict[str, Any]] = []
        for entry in self._manifest_files(manifest):
            path = safe_manifest_path(entry.get("path"))
            if path is None:
                continue
            group = "ontology_ir" if path in materialized_ir_refs else artifact_group(path)
            artifacts.append(
                {
                    "path": path,
                    "root": entry.get("root")
                    if isinstance(entry.get("root"), str)
                    else path.split("/", 1)[0],
                    "label": artifact_label(path),
                    "group": group,
                    "size_bytes": entry.get("size_bytes")
                    if isinstance(entry.get("size_bytes"), int)
                    else None,
                    "sha256": entry.get("sha256") if isinstance(entry.get("sha256"), str) else None,
                    "url": self._artifact_url(path),
                    "referenced_by_package_index": path in materialized_ir_refs,
                }
            )
        return HTTPStatus.OK, build_artifact_catalog(
            source={
                "provider": "http",
                "read_only": True,
                "artifact_base_url": self.normalized_base_url,
                "manifest": self.manifest_url,
            },
            artifacts=artifacts,
            manifest=manifest,
        )

    def read_artifact_content(self, path: str) -> tuple[int, dict[str, Any]]:
        safe_path = safe_manifest_path(path)
        if safe_path is None:
            return HTTPStatus.BAD_REQUEST, {
                "error": "Invalid artifact path.",
                "reason": "invalid_artifact_path",
                "path": path,
            }
        manifest, manifest_error = self._read_manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        if not self._has_artifact(manifest, safe_path):
            return HTTPStatus.NOT_FOUND, {
                "error": "Artifact is not listed in artifact_manifest.json.",
                "reason": "missing_artifact",
                "path": safe_path,
                "manifest": self.manifest_url,
            }
        manifest_entry = next(
            (
                entry
                for entry in self._manifest_files(manifest)
                if safe_manifest_path(entry.get("path")) == safe_path
            ),
            None,
        )
        manifest_size = (
            manifest_entry.get("size_bytes")
            if isinstance(manifest_entry, dict)
            and isinstance(manifest_entry.get("size_bytes"), int)
            else None
        )
        if manifest_size is not None and manifest_size > ARTIFACT_CONTENT_MAX_BYTES:
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                "error": "Artifact exceeds preview limit.",
                "reason": "artifact_too_large",
                "path": safe_path,
                "max_bytes": ARTIFACT_CONTENT_MAX_BYTES,
            }
        url = self._artifact_url(safe_path)
        status, text, error = http_get_text(url, max_bytes=ARTIFACT_CONTENT_MAX_BYTES)
        if error is not None or status != HTTPStatus.OK or text is None:
            return status, {
                "error": "Artifact could not be read.",
                "reason": "artifact_fetch_failed",
                "path": safe_path,
                "url": url,
                "detail": error["detail"] if error is not None else f"HTTP {int(status)}",
            }
        return HTTPStatus.OK, decode_artifact_content(
            path=safe_path,
            text=text,
            source={
                "provider": "http",
                "read_only": True,
                "url": url,
                "manifest": self.manifest_url,
            },
        )

    def read_ontology_semantic_review_surface(self) -> tuple[int, dict[str, Any]]:
        status, payload = self._read_json_artifact(
            specgraph_surfaces.ONTOLOGY_SEMANTIC_REVIEW_SURFACE_FILENAME,
            build_hint=(
                f"{specgraph_surfaces.ONTOLOGY_SEMANTIC_REVIEW_SURFACE_BUILD_HINT} in SpecGraph"
            ),
        )
        if status != HTTPStatus.OK:
            return status, payload
        return specgraph_surfaces.validate_ontology_semantic_review_surface_envelope(payload)

    def read_ontology_review_dashboard(self) -> tuple[int, dict[str, Any]]:
        status, payload = self._read_json_artifact(
            specgraph_surfaces.ONTOLOGY_REVIEW_DASHBOARD_FILENAME,
            build_hint=(
                f"{specgraph_surfaces.ONTOLOGY_SEMANTIC_REVIEW_SURFACE_BUILD_HINT} in SpecGraph"
            ),
        )
        if status != HTTPStatus.OK:
            return status, payload
        return specgraph_surfaces.validate_ontology_review_dashboard_envelope(payload)

    def read_ontology_owner_decision_review(self) -> tuple[int, dict[str, Any]]:
        status, payload = self._read_json_artifact(
            specgraph_surfaces.ONTOLOGY_OWNER_DECISION_REVIEW_FILENAME,
            build_hint=(
                f"{specgraph_surfaces.ONTOLOGY_SEMANTIC_REVIEW_SURFACE_BUILD_HINT} in SpecGraph"
            ),
        )
        if status != HTTPStatus.OK:
            return status, payload
        return specgraph_surfaces.validate_ontology_owner_decision_review_envelope(payload)

    def read_spec_ontology_validation_report(self) -> tuple[int, dict[str, Any]]:
        status, payload = self._read_json_artifact(
            specgraph_surfaces.SPEC_ONTOLOGY_VALIDATION_FILENAME,
            build_hint=(f"{specgraph_surfaces.SPEC_ONTOLOGY_VALIDATION_BUILD_HINT} in SpecGraph"),
        )
        if status != HTTPStatus.OK:
            return status, payload
        return specgraph_surfaces.validate_spec_ontology_validation_envelope(payload)

    def read_specpm_lifecycle(self) -> tuple[int, dict[str, Any]]:
        return HTTPStatus.SERVICE_UNAVAILABLE, {
            "error": "SpecPM lifecycle source is not available from the HTTP artifact provider.",
            "source": SourceHealth(
                name="specpm_lifecycle",
                path=self.normalized_base_url,
                status="not_configured",
            ).to_json(),
        }


@dataclass(frozen=True)
class ProductWorkspaceHttpProvider:
    """Readonly HTTP product workspace provider over idea-to-spec artifacts."""

    delegate: HttpSpecGraphProvider
    workspace_id: str

    kind = "http-product-workspace"

    @property
    def artifact_run_dir_ref(self) -> str:
        return f"runs/{self.workspace_id}"

    def _source(self, *, surface: str) -> dict[str, Any]:
        return {
            "provider": self.kind,
            "workspace_id": self.workspace_id,
            "surface": surface,
            "read_only": True,
            "artifact_base_url": self.delegate.normalized_base_url,
            "manifest": self.delegate.manifest_url,
        }

    def _manifest(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        return self.delegate._read_manifest()

    def _workspace_unavailable(self, surface: str) -> tuple[HTTPStatus, dict[str, Any]]:
        return (
            HTTPStatus.NOT_FOUND,
            {
                "api_version": SPECSPACE_API_VERSION,
                "error": "Product workspace surface is not available.",
                "reason": "product_workspace_surface_unavailable",
                "workspace_id": self.workspace_id,
                "surface": surface,
                "source": self._source(surface=surface),
            },
        )

    def _read_runs_json_path(
        self,
        manifest: dict[str, Any],
        path: str,
    ) -> dict[str, Any] | None:
        if not self.delegate._has_artifact(manifest, path):
            return None
        expected_sha256 = self._manifest_sha256(manifest, path)
        if expected_sha256 is None or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
            return None
        status, text, error = self.delegate._read_artifact_text(path)
        if error is not None or status != HTTPStatus.OK or text is None:
            return None
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected_sha256:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def _manifest_sha256(self, manifest: dict[str, Any], path: str) -> str | None:
        for entry in self.delegate._manifest_files(manifest):
            if entry.get("path") == path and isinstance(entry.get("sha256"), str):
                return entry["sha256"]
        return None

    def _read_workspace_run_artifacts(
        self,
        manifest: dict[str, Any],
        *,
        filenames: tuple[str, ...],
        run_dir_ref: str | None = None,
    ) -> dict[str, Any]:
        initialization_filename = idea_to_spec_workspace.PLATFORM_PRODUCT_WORKSPACE_INITIALIZATION_EXECUTION_REPORT_ARTIFACT
        selected = [
            filename
            for filename in filenames
            if filename != initialization_filename
            and self.delegate._has_artifact(
                manifest,
                (f"{run_dir_ref}/{filename}" if run_dir_ref is not None else f"runs/{filename}"),
            )
        ]
        if not selected:
            return {}

        def load(filename: str) -> tuple[str, dict[str, Any] | None]:
            if run_dir_ref is None:
                payload = self.delegate._read_optional_runs_json_data(
                    manifest,
                    filename,
                )
            else:
                payload = self._read_runs_json_path(
                    manifest,
                    f"{run_dir_ref}/{filename}",
                )
            return filename, payload

        max_workers = min(
            HTTP_PRODUCT_WORKSPACE_MAX_WORKERS,
            max(1, len(selected)),
        )
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            loaded = executor.map(load, selected)
            return {filename: payload for filename, payload in loaded if payload is not None}

    def _workspace_artifacts(
        self,
        manifest: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        initialization_filename = idea_to_spec_workspace.PLATFORM_PRODUCT_WORKSPACE_INITIALIZATION_EXECUTION_REPORT_ARTIFACT
        initialization_path = f"runs/{initialization_filename}"
        initialization = self._read_runs_json_path(manifest, initialization_path)
        source_sha256 = self._manifest_sha256(manifest, initialization_path)
        binding = product_workspace_binding.project_published_initialization_binding(
            initialization,
            workspace_id=self.workspace_id,
            source_ref=initialization_path,
            source_sha256=source_sha256 or "",
        )
        if binding.get("status") != "ready" or binding.get("trusted") is not True:
            artifacts = self._read_workspace_run_artifacts(
                manifest,
                filenames=idea_to_spec_workspace.WORKSPACE_RUN_ARTIFACTS,
            )
            if initialization is not None:
                artifacts[initialization_filename] = initialization
            return artifacts, binding
        run_dir_ref = _text(_record(binding.get("routing")).get("platform_default_run_dir_ref"))
        if run_dir_ref != f"runs/{self.workspace_id}":
            return artifacts, {
                "available": True,
                "status": "invalid",
                "trusted": False,
                "workspace_id": self.workspace_id,
                "reasons": ["workspace_binding_run_dir_invalid"],
            }
        artifacts = self._read_workspace_run_artifacts(
            manifest,
            filenames=idea_to_spec_workspace.WORKSPACE_RUN_ARTIFACTS,
            run_dir_ref=run_dir_ref,
        )
        artifacts[initialization_filename] = initialization
        return artifacts, binding

    def _candidate_spec_nodes(
        self,
        manifest: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        candidate_graph = self.delegate._read_optional_runs_json_data(
            manifest,
            idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT,
        )
        if candidate_graph is None:
            return [], [
                {
                    "file_name": f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}",
                    "message": "Candidate spec graph artifact is not available.",
                }
            ]
        return _candidate_graph_to_spec_nodes(candidate_graph), []

    def _artifact_paths(self, manifest: dict[str, Any]) -> set[str]:
        manifest_paths = self.delegate._manifest_path_set(manifest)
        initialization_filename = idea_to_spec_workspace.PLATFORM_PRODUCT_WORKSPACE_INITIALIZATION_EXECUTION_REPORT_ARTIFACT
        initialization_path = f"runs/{initialization_filename}"
        initialization = self._read_runs_json_path(manifest, initialization_path)
        source_sha256 = self._manifest_sha256(manifest, initialization_path)
        binding = product_workspace_binding.project_published_initialization_binding(
            initialization,
            workspace_id=self.workspace_id,
            source_ref=initialization_path,
            source_sha256=source_sha256 or "",
        )
        run_dir_ref = _text(_record(binding.get("routing")).get("platform_default_run_dir_ref"))
        prefix = (
            run_dir_ref
            if binding.get("status") == "ready"
            and binding.get("trusted") is True
            and run_dir_ref == f"runs/{self.workspace_id}"
            else "runs"
        )
        paths = {
            (initialization_path if filename == initialization_filename else f"{prefix}/{filename}")
            for filename in WORKSPACE_RAW_PREVIEW_RUN_ARTIFACTS
            if (
                initialization_path
                if filename == initialization_filename
                else f"{prefix}/{filename}"
            )
            in manifest_paths
        }
        decision_status, decision_payload = self.read_product_workspace_decisions()
        if decision_status == HTTPStatus.OK and decision_payload.get("available") is True:
            paths.update(
                item["source_ref"]
                for item in decision_payload["decisions"]
                if item.get("source_ref") in manifest_paths
            )
        return paths

    def health(self) -> dict[str, Any]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return {
                "api_version": SPECSPACE_API_VERSION,
                "deployment": deployment_metadata(),
                "provider": self.kind,
                "workspace_id": self.workspace_id,
                "read_only": True,
                "status": "unavailable",
                "sources": {
                    "artifact_manifest": manifest_error["source"],
                    "candidate_spec_graph": SourceHealth(
                        name="candidate_spec_graph",
                        path=None,
                        status="not_configured",
                    ).to_json(),
                },
            }
        assert manifest is not None
        candidate_path = f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}"
        candidate_graph = self.delegate._read_optional_runs_json_data(
            manifest,
            idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT,
        )
        return {
            "api_version": SPECSPACE_API_VERSION,
            "deployment": deployment_metadata(),
            "provider": self.kind,
            "workspace_id": self.workspace_id,
            "read_only": True,
            "status": "ok" if candidate_graph is not None else "degraded",
            "artifact_base_url": self.delegate.normalized_base_url,
            "generated_at": manifest.get("generated_at"),
            "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            "sources": {
                "artifact_manifest": SourceHealth(
                    name="artifact_manifest",
                    path=self.delegate.manifest_url,
                    status="ok",
                    item_count=len(self.delegate._manifest_files(manifest)),
                ).to_json(),
                "candidate_spec_graph": SourceHealth(
                    name="candidate_spec_graph",
                    path=self.delegate._artifact_url(candidate_path),
                    status="ok" if candidate_graph is not None else "missing",
                ).to_json(),
            },
        }

    def capabilities(self, handler: CapabilityContext) -> dict[str, bool]:
        capabilities = capabilities_api.build_capabilities(handler)
        manifest, _ = self._manifest()
        candidate_available = False
        if manifest is not None:
            candidate_available = self.delegate._has_artifact(
                manifest,
                f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}",
            )
        capabilities.update(
            {
                "spec_graph": candidate_available,
                "spec_markdown_export": candidate_available,
                "spec_compile": False,
                "graph_dashboard": False,
                "spec_overlay": False,
                "specpm_preview": False,
                "exploration_preview": False,
                "exploration_surfaces": False,
                "exploration_preview_build": False,
                "viewer_surfaces_build": False,
            }
        )
        return capabilities

    def read_spec_graph(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        nodes, load_errors = self._candidate_spec_nodes(manifest)
        graph = specgraph.build_spec_graph(nodes, load_errors)
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "workspace_id": self.workspace_id,
            "spec_dir": f"runs/{idea_to_spec_workspace.CANDIDATE_SPEC_GRAPH_ARTIFACT}",
            "artifact_base_url": self.delegate.normalized_base_url,
            "manifest": {
                "generated_at": manifest.get("generated_at"),
                "git": manifest.get("git") if isinstance(manifest.get("git"), dict) else None,
            },
            "source": self._source(surface="candidate_spec_graph"),
            "graph": graph,
            "summary": graph["summary"],
        }

    def read_product_workspace_decisions(self) -> tuple[HTTPStatus, dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        if not self.delegate._has_artifact(manifest, PRODUCT_WORKSPACE_DECISION_ARTIFACT):
            return _decisions_unavailable(self.workspace_id)
        expected_digest = self._manifest_sha256(manifest, PRODUCT_WORKSPACE_DECISION_ARTIFACT)
        status, text, error = self.delegate._read_artifact_text(PRODUCT_WORKSPACE_DECISION_ARTIFACT)
        if error is not None or status != HTTPStatus.OK or text is None:
            return _decisions_invalid(
                self.workspace_id, "manifest-declared artifact could not be read"
            )
        if (
            expected_digest is None
            or hashlib.sha256(text.encode("utf-8")).hexdigest() != expected_digest
        ):
            return _decisions_invalid(
                self.workspace_id, "manifest digest is missing or does not match"
            )
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            return _decisions_invalid(self.workspace_id, str(exc))
        status, result = _validate_product_workspace_decisions(payload, self.workspace_id)
        if status == HTTPStatus.OK and result.get("available") is True:
            for item in result["decisions"]:
                source_ref = item["source_ref"]
                source_sha256 = item["source_sha256"]
                if self._manifest_sha256(
                    manifest, source_ref
                ) != source_sha256 or not self.delegate._has_artifact(manifest, source_ref):
                    return _decisions_invalid(
                        self.workspace_id,
                        "a source_ref is undeclared or its digest differs from the manifest",
                    )
                source_status, source_text, source_error = self.delegate._read_artifact_text(
                    source_ref,
                    refresh=True,
                )
                if (
                    source_error is not None
                    or source_status != HTTPStatus.OK
                    or source_text is None
                    or hashlib.sha256(source_text.encode("utf-8")).hexdigest() != source_sha256
                ):
                    return _decisions_invalid(
                        self.workspace_id,
                        "a source_ref is missing or its bytes do not match source_sha256",
                    )
        return status, result

    def read_spec_node(self, node_id: str) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        nodes, _ = self._candidate_spec_nodes(manifest)
        detail = specgraph.get_spec_node_detail(nodes, node_id)
        if detail is None:
            return HTTPStatus.NOT_FOUND, {
                "error": f"Candidate spec node '{node_id}' not found",
                "workspace_id": self.workspace_id,
            }
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "workspace_id": self.workspace_id,
            "node_id": node_id,
            "data": detail,
        }

    def read_spec_markdown(
        self,
        root_id: str,
        options: spec_compile.CompileOptions,
    ) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        nodes, load_errors = self._candidate_spec_nodes(manifest)
        return build_spec_markdown_response(
            nodes=nodes,
            load_errors=load_errors,
            root_id=root_id,
            options=options,
            source=self._source(surface="candidate_spec_markdown"),
        )

    def compile_spec_markdown(
        self,
        handler: CapabilityContext,
        root_id: str,
        options: spec_compile.CompileOptions,
        *,
        scope: str,
    ) -> tuple[int, dict[str, Any]]:
        return compile_spec_markdown_with_provider(self, handler, root_id, options, scope=scope)

    def read_recent_runs(
        self,
        *,
        limit: int,
        since_iso: str | None,
    ) -> tuple[int, dict[str, Any]]:
        _ = (limit, since_iso)
        return HTTPStatus.OK, {
            "api_version": SPECSPACE_API_VERSION,
            "workspace_id": self.workspace_id,
            "runs": [],
            "entry_count": 0,
            "source": self._source(surface="recent_runs"),
        }

    def read_spec_activity(
        self,
        *,
        limit_raw: str | None,
        since_raw: str | None,
    ) -> tuple[int, dict[str, Any]]:
        _ = (limit_raw, since_raw)
        return HTTPStatus.OK, _empty_spec_activity_feed(
            source=self._source(surface="spec_activity")
        )

    def read_implementation_work_index(
        self,
        *,
        limit_raw: str | None,
    ) -> tuple[int, dict[str, Any]]:
        _ = limit_raw
        return HTTPStatus.OK, _empty_implementation_work_index(
            source=self._source(surface="implementation_work")
        )

    def read_proposal_spec_trace_index(self) -> tuple[int, dict[str, Any]]:
        return HTTPStatus.OK, _empty_proposal_spec_trace_index(
            source=self._source(surface="proposal_spec_trace")
        )

    def read_proposals(self) -> tuple[int, dict[str, Any]]:
        return proposals.read_file_proposal_index(runs_dir=None, specgraph_dir=None)

    def read_practical_ontology(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("practical_ontology")

    def read_ontology_workbench(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_workbench")

    def read_idea_to_spec_workspace(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        artifacts, binding = self._workspace_artifacts(manifest)
        payload = idea_to_spec_workspace.build_idea_to_spec_workspace(
            artifacts=artifacts,
            source=self._source(surface="idea_to_spec_workspace"),
        )
        payload["workspace_binding"] = binding
        return HTTPStatus.OK, payload

    def read_metrics(self) -> tuple[int, dict[str, Any]]:
        return metrics.read_file_metrics_index(runs_dir=None)

    def read_agent_surfaces(self) -> tuple[int, dict[str, Any]]:
        return agent_surfaces.read_file_agent_surface_index(runs_dir=None)

    def read_artifact_catalog(self) -> tuple[int, dict[str, Any]]:
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        workspace_paths = self._artifact_paths(manifest)
        artifacts: list[dict[str, Any]] = []
        for entry in self.delegate._manifest_files(manifest):
            path = safe_manifest_path(entry.get("path"))
            if path is None or path not in workspace_paths:
                continue
            artifacts.append(
                {
                    "path": path,
                    "root": "runs",
                    "label": artifact_label(path),
                    "group": "product_workspace",
                    "size_bytes": entry.get("size_bytes")
                    if isinstance(entry.get("size_bytes"), int)
                    else None,
                    "sha256": entry.get("sha256") if isinstance(entry.get("sha256"), str) else None,
                    "url": self.delegate._artifact_url(path),
                }
            )
        return HTTPStatus.OK, build_artifact_catalog(
            source=self._source(surface="artifact_catalog"),
            artifacts=artifacts,
            manifest=manifest,
        )

    def read_artifact_content(self, path: str) -> tuple[int, dict[str, Any]]:
        safe_path = safe_manifest_path(path)
        if safe_path is None:
            return HTTPStatus.BAD_REQUEST, {
                "error": "Invalid artifact path.",
                "reason": "invalid_artifact_path",
                "path": path,
            }
        decision_source_digest: str | None = None
        if safe_path.startswith("specs/"):
            decisions_status, decisions_payload = self.read_product_workspace_decisions()
            if decisions_status != HTTPStatus.OK:
                return decisions_status, decisions_payload
            decision_source_digest = next(
                (
                    item["source_sha256"]
                    for item in decisions_payload.get("decisions", [])
                    if item.get("source_ref") == safe_path
                ),
                None,
            )
        manifest, manifest_error = self._manifest()
        if manifest_error is not None:
            return HTTPStatus.SERVICE_UNAVAILABLE, manifest_error
        assert manifest is not None
        if safe_path not in self._artifact_paths(manifest):
            return HTTPStatus.NOT_FOUND, {
                "error": "Artifact is not available from the product workspace.",
                "reason": "missing_product_workspace_artifact",
                "path": safe_path,
                "workspace_id": self.workspace_id,
            }
        manifest_entry = next(
            (
                entry
                for entry in self.delegate._manifest_files(manifest)
                if safe_manifest_path(entry.get("path")) == safe_path
            ),
            None,
        )
        manifest_size = (
            manifest_entry.get("size_bytes")
            if isinstance(manifest_entry, dict)
            and isinstance(manifest_entry.get("size_bytes"), int)
            else None
        )
        if manifest_size is not None and manifest_size > ARTIFACT_CONTENT_MAX_BYTES:
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                "error": "Artifact exceeds preview limit.",
                "reason": "artifact_too_large",
                "path": safe_path,
                "max_bytes": ARTIFACT_CONTENT_MAX_BYTES,
            }
        url = self.delegate._artifact_url(safe_path)
        status, text, error = http_get_text(url, max_bytes=ARTIFACT_CONTENT_MAX_BYTES)
        if error is not None or status != HTTPStatus.OK or text is None:
            return status, {
                "error": "Artifact could not be read.",
                "reason": "artifact_fetch_failed",
                "path": safe_path,
                "url": url,
                "detail": error["detail"] if error is not None else f"HTTP {int(status)}",
            }
        if (
            decision_source_digest is not None
            and hashlib.sha256(text.encode("utf-8")).hexdigest() != decision_source_digest
        ):
            return _decisions_invalid(
                self.workspace_id,
                "Decision source bytes changed before the source preview was read",
            )
        return HTTPStatus.OK, decode_artifact_content(
            path=safe_path,
            text=text,
            source=self._source(surface="artifact_content"),
        )

    def read_ontology_semantic_review_surface(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_semantic_review")

    def read_ontology_review_dashboard(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_review_dashboard")

    def read_ontology_owner_decision_review(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_owner_decision_review")

    def read_spec_ontology_validation_report(self) -> tuple[int, dict[str, Any]]:
        return self._workspace_unavailable("ontology_compliance_review")

    def read_specpm_lifecycle(self) -> tuple[HTTPStatus, dict[str, Any]]:
        return self._workspace_unavailable("specpm_lifecycle")


def safe_manifest_path(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("/") or "\\" in value or "://" in value:
        return None
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return None
    return path.as_posix()


def prune_expired_text_cache(cache: HttpArtifactCache, *, now: float, ttl_seconds: int) -> None:
    if cache.text_by_path is None:
        return
    expired = [
        path for path, (loaded_at, _) in cache.text_by_path.items() if now - loaded_at > ttl_seconds
    ]
    for path in expired:
        del cache.text_by_path[path]


def http_get_text(
    url: str,
    *,
    max_bytes: int = HTTP_ARTIFACT_MAX_BYTES,
    range_bytes: int | None = None,
    allow_truncated: bool = False,
) -> tuple[int, str | None, dict[str, str] | None]:
    headers = {"User-Agent": "SpecSpace/0.1"}
    if range_bytes is not None:
        headers["Range"] = f"bytes=0-{max(0, range_bytes - 1)}"
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=HTTP_ARTIFACT_TIMEOUT_SECONDS) as response:
            raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes and not allow_truncated:
                return (
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    None,
                    {"detail": f"artifact exceeds {max_bytes} bytes"},
                )
            raw = raw[:max_bytes]
            charset = response.headers.get_content_charset() or "utf-8"
            return HTTPStatus(response.status), raw.decode(charset), None
    except HTTPError as exc:
        return exc.code, None, {"detail": f"HTTP {exc.code}"}
    except (OSError, TimeoutError, UnicodeDecodeError, URLError) as exc:
        return HTTPStatus.SERVICE_UNAVAILABLE, None, {"detail": str(exc)}


def manifest_timestamp(manifest: dict[str, Any]) -> tuple[float, str]:
    generated_at = manifest.get("generated_at")
    if isinstance(generated_at, str):
        try:
            dt = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
            return dt.timestamp(), dt.astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
    now = datetime.now(tz=timezone.utc)
    return now.timestamp(), now.isoformat()


def http_envelope(url: str, manifest: dict[str, Any], data: Any) -> dict[str, Any]:
    mtime, mtime_iso = manifest_timestamp(manifest)
    return {
        "path": url,
        "mtime": mtime,
        "mtime_iso": mtime_iso,
        "data": data,
    }


def harvest_run_meta_text(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("title", "run_kind", "completion_status", "execution_profile", "child_model"):
        match = re.search(
            rf'"{re.escape(key)}"\s*:\s*(?P<value>{specgraph_surfaces.JSON_STRING_RE})',
            text[:4096],
        )
        if match:
            try:
                out[key] = json.loads(match.group("value"))
            except json.JSONDecodeError:
                pass
    match = re.search(r'"run_duration_sec"\s*:\s*([0-9.]+)', text[:4096])
    if match:
        try:
            out["duration_sec"] = float(match.group(1))
        except ValueError:
            pass
    return out


def normalize_workspace_id(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().lower().replace("_", "-")
    if normalized in BOOTSTRAP_WORKSPACE_ALIASES:
        return BOOTSTRAP_WORKSPACE_ID
    product_workspace_id = normalize_product_workspace_id(normalized)
    if product_workspace_id is not None:
        return product_workspace_id
    return None


def artifact_base_url_for_workspace(server: Any, workspace_id: str | None) -> str | None:
    normalized_workspace_id = normalize_workspace_id(workspace_id)
    if normalized_workspace_id is not None and normalized_workspace_id != BOOTSTRAP_WORKSPACE_ID:
        configured_product_urls = product_workspace_artifact_base_url_map(server)
        binding = product_workspace_binding.discover_binding(
            server,
            workspace_id=normalized_workspace_id,
        )
        bound_url = (
            _text(_record(binding.get("routing")).get("product_artifact_base_url")).strip() or None
        )
        if binding.get("status") == "ready" and bound_url is not None:
            root_artifact_base_url = getattr(server, "artifact_base_url", None)
            has_root_static_base = isinstance(root_artifact_base_url, str) and bool(
                root_artifact_base_url.strip()
            )
            binding_root_artifact_base_url = _text(
                _record(binding.get("routing")).get("root_artifact_base_url")
            )
            root_static_base_matches_binding = (
                has_root_static_base
                and binding_root_artifact_base_url is not None
                and root_artifact_base_url.strip() == binding_root_artifact_base_url
            )
            if (
                root_static_base_matches_binding
                or normalized_workspace_id in configured_product_urls
            ):
                return bound_url
            # A local initialized workspace has a trusted binding before its
            # first static bundle exists. Keep production HTTP routing explicit,
            # but let local development read the binding-scoped file runs.
            return None
        return configured_product_urls.get(normalized_workspace_id)
    artifact_base_url = getattr(server, "artifact_base_url", None)
    return (
        artifact_base_url.strip()
        if isinstance(artifact_base_url, str) and artifact_base_url.strip()
        else None
    )


def runs_dir_for_workspace(server: Any, workspace_id: str | None) -> Path | None:
    """Resolve the local product run directory from a trusted durable binding."""
    return product_workspace_binding.workspace_runs_dir(
        server,
        workspace_id=normalize_product_workspace_id(workspace_id),
    )


def managed_workspace_binding_error(
    server: Any,
    workspace_id: str | None,
) -> dict[str, Any] | None:
    normalized = normalize_product_workspace_id(workspace_id)
    if normalized is None:
        return {
            "error": "Managed product operation requires a safe workspace_id.",
            "reason": "durable_workspace_binding_workspace_invalid",
        }
    binding = product_workspace_binding.discover_binding(
        server,
        workspace_id=normalized,
    )
    if binding.get("status") == "ready" and binding.get("trusted") is True:
        return None
    if getattr(server, "allow_legacy_workspace_execution", False) is True:
        return None
    return {
        "error": "Managed product operation requires a ready durable workspace binding.",
        "reason": "durable_workspace_binding_not_ready",
        "workspace_id": normalized,
        "binding_status": binding.get("status"),
        "binding_reasons": binding.get("reasons", []),
        "next_action": "Run controlled workspace initialization or migrate the legacy workspace binding before retrying.",
    }


def workspace_initialization_report_path(
    server: Any,
    workspace_id: str | None,
) -> Path | None:
    return product_workspace_binding.binding_report_path(
        server,
        workspace_id=normalize_product_workspace_id(workspace_id),
    )


def provider_from_server(server: Any, workspace_id: str | None = None) -> SpecSpaceProvider:
    normalized_workspace_id = normalize_workspace_id(workspace_id)
    artifact_base_url = artifact_base_url_for_workspace(server, workspace_id)
    if isinstance(artifact_base_url, str) and artifact_base_url.strip():
        cache_by_url = getattr(server, "artifact_cache_by_url", None)
        if not isinstance(cache_by_url, dict):
            cache_by_url = {}
            setattr(server, "artifact_cache_by_url", cache_by_url)
        cache = cache_by_url.get(artifact_base_url)
        if not isinstance(cache, HttpArtifactCache):
            cache = HttpArtifactCache()
            cache_by_url[artifact_base_url] = cache
        http_provider = HttpSpecGraphProvider(base_url=artifact_base_url.strip(), cache=cache)
        if (
            normalized_workspace_id is not None
            and normalized_workspace_id != BOOTSTRAP_WORKSPACE_ID
        ):
            return ProductWorkspaceHttpProvider(
                delegate=http_provider,
                workspace_id=normalized_workspace_id,
            )
        return http_provider

    spec_dir = getattr(server, "spec_dir", None)
    specgraph_dir = getattr(server, "specgraph_dir", None)
    runs_dir = getattr(server, "runs_dir", None)
    if runs_dir is None:
        runs_dir = specgraph_surfaces.runs_dir_from_context(spec_dir, specgraph_dir)
    artifact_run_dir_ref = None
    pre_candidate_only = False
    workspace_runs_verified = False
    if normalized_workspace_id is not None and normalized_workspace_id != BOOTSTRAP_WORKSPACE_ID:
        binding = product_workspace_binding.discover_binding(
            server,
            workspace_id=normalized_workspace_id,
        )
        if binding.get("status") == "ready":
            bound_runs_dir = product_workspace_binding.workspace_runs_dir(
                server,
                workspace_id=normalized_workspace_id,
            )
            if bound_runs_dir is not None:
                # The resolver preserves legacy fallback to global runs on an
                # incomplete binding. That fallback cannot establish diagram scope.
                workspace_runs_verified = (
                    binding.get("trusted") is True
                    and isinstance(runs_dir, Path)
                    and bound_runs_dir.resolve() != runs_dir.resolve()
                    and bound_runs_dir.resolve().is_relative_to(runs_dir.resolve())
                    and bound_runs_dir.resolve() == (runs_dir / normalized_workspace_id).resolve()
                )
                runs_dir = bound_runs_dir
                artifact_run_dir_ref = f"runs/{normalized_workspace_id}"
        else:
            # Before initialization, expose only scoped pre-candidate artifacts
            # for an active creation request. Candidate fallback remains disabled.
            from viewer import product_workspace_creation_requests

            creation_status, creation_state = product_workspace_creation_requests.read_state(
                server,
                workspace_id=normalized_workspace_id,
            )
            has_active_request = creation_status == HTTPStatus.OK and any(
                isinstance(entry, dict)
                and entry.get("workspace_id") == normalized_workspace_id
                and entry.get("status") == "requested"
                for entry in creation_state.get("requests", [])
            )
            if has_active_request and isinstance(runs_dir, Path):
                scoped_runs_dir = runs_dir / normalized_workspace_id
                if scoped_runs_dir.is_dir() and not scoped_runs_dir.is_symlink():
                    runs_dir = scoped_runs_dir
                    artifact_run_dir_ref = f"runs/{normalized_workspace_id}"
                    pre_candidate_only = True
    file_provider = FileSpecGraphProvider(
        spec_nodes_dir=spec_dir,
        runs_dir=runs_dir,
        specgraph_dir=specgraph_dir,
    )
    if normalized_workspace_id is not None and normalized_workspace_id != BOOTSTRAP_WORKSPACE_ID:
        return ProductWorkspaceFileProvider(
            delegate=file_provider,
            workspace_id=normalized_workspace_id,
            artifact_run_dir_ref=artifact_run_dir_ref,
            pre_candidate_only=pre_candidate_only,
            workspace_runs_verified=workspace_runs_verified,
        )
    return file_provider


def workspace_catalog(server: Any) -> dict[str, Any]:
    default_artifact_base_url = artifact_base_url_for_workspace(server, BOOTSTRAP_WORKSPACE_ID)
    product_artifact_base_urls = product_workspace_artifact_base_url_map(server)
    product_workspaces_by_id: dict[str, dict[str, Any]] = {
        str(workspace["id"]): dict(workspace)
        for workspace in DEFAULT_PRODUCT_WORKSPACE_CATALOG
        if normalize_product_workspace_id(workspace.get("id")) is not None
    }
    for workspace_id in product_artifact_base_urls:
        product_workspaces_by_id.setdefault(
            workspace_id,
            {
                "id": workspace_id,
                "display_name": product_workspace_display_name(workspace_id),
                "route": product_workspace_route(workspace_id),
                "aliases": [],
            },
        )
    product_workspaces = []
    for workspace_id in sorted(product_workspaces_by_id):
        workspace = product_workspaces_by_id[workspace_id]
        artifact_base_url = artifact_base_url_for_workspace(server, workspace_id)
        product_workspaces.append(
            {
                "id": workspace_id,
                "display_name": workspace.get("display_name")
                if isinstance(workspace.get("display_name"), str)
                else product_workspace_display_name(workspace_id),
                "route": workspace.get("route")
                if isinstance(workspace.get("route"), str)
                else product_workspace_route(workspace_id),
                "aliases": workspace.get("aliases")
                if isinstance(workspace.get("aliases"), list)
                else [],
                "workflow_lane": "product_idea_to_spec",
                "target_repository_role": "product_spec_workspace",
                "surface_mode": "product_idea_to_spec",
                "artifact_base_url": artifact_base_url,
                "provider": "http-product-workspace"
                if artifact_base_url
                else "file-product-workspace",
                "selected_by_default": False,
                "uses_default_artifact_base_url": False,
            }
        )
    return {
        "api_version": SPECSPACE_API_VERSION,
        "artifact_kind": "specspace_workspace_catalog",
        "schema_version": 1,
        "read_only": True,
        "workspaces": [
            {
                "id": BOOTSTRAP_WORKSPACE_ID,
                "display_name": "SpecGraph",
                "route": "/",
                "aliases": [],
                "workflow_lane": "specgraph_bootstrap_showcase",
                "target_repository_role": "specgraph_bootstrap",
                "surface_mode": "bootstrap_showcase",
                "artifact_base_url": default_artifact_base_url,
                "provider": "http" if default_artifact_base_url else "file",
                "selected_by_default": True,
            },
            *product_workspaces,
        ],
    }


def specpm_registry_url_from_server(server: Any) -> str | None:
    registry_url = getattr(server, "specpm_registry_url", None)
    return (
        registry_url.strip().rstrip("/")
        if isinstance(registry_url, str) and registry_url.strip()
        else None
    )


def health_with_specpm_registry(server: Any, provider: SpecSpaceProvider) -> dict[str, Any]:
    health = provider.health()
    sources = health.get("sources")
    if not isinstance(sources, dict):
        return health
    return {
        **health,
        "sources": {
            **sources,
            SPECPM_REGISTRY_SOURCE_NAME: specpm_registry_source(
                specpm_registry_url_from_server(server)
            ),
            "agent_workbench_conversations": agent_workbench.agent_workbench_source(server),
        },
    }


def _specpm_registry_endpoint_url(registry_url: str, endpoint: str) -> str:
    return f"{registry_url.rstrip('/')}/{endpoint.lstrip('/')}"


def _read_specpm_registry_json(
    registry_url: str, endpoint: str
) -> tuple[int, dict[str, Any] | None, dict[str, Any] | None]:
    url = _specpm_registry_endpoint_url(registry_url, endpoint)
    status, text, error = http_get_text(url)
    if error is not None:
        return (
            status,
            None,
            {
                "error": f"SpecPM registry endpoint {endpoint} could not be read.",
                "reason": "registry_fetch_failed",
                "path": url,
                "detail": error["detail"],
            },
        )
    if status != HTTPStatus.OK or text is None:
        return (
            status,
            None,
            {
                "error": f"SpecPM registry endpoint {endpoint} returned HTTP {int(status)}.",
                "reason": "registry_http_error",
                "path": url,
            },
        )
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return (
            HTTPStatus.UNPROCESSABLE_ENTITY,
            None,
            {
                "error": f"SpecPM registry endpoint {endpoint} is not valid JSON.",
                "reason": "invalid_json",
                "path": url,
                "detail": str(exc),
            },
        )
    if not isinstance(payload, dict):
        return (
            HTTPStatus.UNPROCESSABLE_ENTITY,
            None,
            {
                "error": f"SpecPM registry endpoint {endpoint} did not return a JSON object.",
                "reason": "invalid_payload",
                "path": url,
            },
        )
    if payload.get("apiVersion") != SPECPM_REGISTRY_API_VERSION:
        return (
            HTTPStatus.UNPROCESSABLE_ENTITY,
            None,
            {
                "error": f"SpecPM registry endpoint {endpoint} has unsupported apiVersion.",
                "reason": "unsupported_api_version",
                "path": url,
                "apiVersion": payload.get("apiVersion"),
            },
        )
    return HTTPStatus.OK, payload, None


def read_specpm_registry_summary(server: Any) -> tuple[int, dict[str, Any]]:
    registry_url = specpm_registry_url_from_server(server)
    if registry_url is None:
        return HTTPStatus.SERVICE_UNAVAILABLE, {
            "api_version": SPECSPACE_API_VERSION,
            "error": "SpecPM registry source is not configured.",
            "source": specpm_registry_source(None),
        }

    status_code, status_payload, status_error = _read_specpm_registry_json(
        registry_url, "v0/status"
    )
    if status_error is not None:
        return status_code, {
            "api_version": SPECSPACE_API_VERSION,
            "source": specpm_registry_source(registry_url),
            **status_error,
        }
    package_status, packages_payload, packages_error = _read_specpm_registry_json(
        registry_url, "v0/packages"
    )
    if packages_error is not None:
        return package_status, {
            "api_version": SPECSPACE_API_VERSION,
            "source": specpm_registry_source(registry_url),
            **packages_error,
        }
    assert status_payload is not None
    assert packages_payload is not None
    return HTTPStatus.OK, {
        "api_version": SPECSPACE_API_VERSION,
        "source": specpm_registry_source(registry_url),
        "registry": status_payload,
        "packages": packages_payload,
    }


def _specpm_registry_not_configured_payload() -> dict[str, Any]:
    return {
        "api_version": SPECSPACE_API_VERSION,
        "error": "SpecPM registry source is not configured.",
        "source": specpm_registry_source(None),
    }


def _specpm_registry_bad_request_payload(error: str) -> dict[str, Any]:
    return {
        "api_version": SPECSPACE_API_VERSION,
        "error": error,
    }


def _has_dot_path_segment(value: str) -> bool:
    return any(segment in {".", ".."} for segment in value.split("/"))


def _read_configured_specpm_registry_endpoint(
    server: Any,
    endpoint: str,
) -> tuple[int, dict[str, Any]]:
    registry_url = specpm_registry_url_from_server(server)
    if registry_url is None:
        return HTTPStatus.SERVICE_UNAVAILABLE, _specpm_registry_not_configured_payload()

    status, payload, error = _read_specpm_registry_json(registry_url, endpoint)
    if error is not None:
        return status, {
            "api_version": SPECSPACE_API_VERSION,
            "source": specpm_registry_source(registry_url),
            **error,
        }
    assert payload is not None
    return HTTPStatus.OK, {
        "api_version": SPECSPACE_API_VERSION,
        "source": specpm_registry_source(registry_url),
        "data": payload,
    }


def read_specpm_registry_package(server: Any, package_id: str) -> tuple[int, dict[str, Any]]:
    if _has_dot_path_segment(package_id):
        return HTTPStatus.BAD_REQUEST, _specpm_registry_bad_request_payload(
            "SpecPM package id must not contain dot path segments.",
        )

    return _read_configured_specpm_registry_endpoint(
        server,
        f"v0/packages/{quote(package_id, safe='')}",
    )


def read_specpm_registry_package_version(
    server: Any,
    package_id: str,
    version: str,
) -> tuple[int, dict[str, Any]]:
    if _has_dot_path_segment(package_id):
        return HTTPStatus.BAD_REQUEST, _specpm_registry_bad_request_payload(
            "SpecPM package id must not contain dot path segments.",
        )

    return _read_configured_specpm_registry_endpoint(
        server,
        f"v0/packages/{quote(package_id, safe='')}/versions/{quote(version, safe='')}",
    )


def versioned_capabilities(
    handler: CapabilityContext, provider: SpecSpaceProvider
) -> dict[str, Any]:
    capabilities = provider.capabilities(handler)
    diagnostics = capabilities_api.build_capability_diagnostics(
        handler,
        provider_kind=provider.kind,
        capabilities=capabilities,
    )
    capabilities = {
        **capabilities,
        "hyperprompt_compile": bool(diagnostics["hyperprompt_compile"]["available"]),
        "agent_passport_cli": bool(diagnostics["agent_passport_cli"]["available"]),
    }
    return {
        "api_version": SPECSPACE_API_VERSION,
        "capabilities": capabilities,
        "diagnostics": diagnostics,
        "provider": {
            "kind": provider.kind,
            "read_only": True,
            "health": provider.health()["status"],
        },
    }
