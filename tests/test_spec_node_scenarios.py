"""Exercise publication binding and failure isolation in the file detail provider."""

import json
from contextlib import ExitStack
from hashlib import sha256
from http import HTTPStatus
from importlib import import_module
from pathlib import Path

import pytest

FileSpecGraphProvider = import_module("viewer.specspace_provider").FileSpecGraphProvider

NODE_ID = "EXAMPLE-TRAY-1"
VERSION = "spec_node_scenarios/v1"
NODE = b"id: EXAMPLE-TRAY-1\r\ntitle: Label a tray\r\nkind: spec\r\n"
PREVIEW = "# language: ru\r\n    | ж |\r\n"


def _fixture(path: Path, kind: str) -> tuple[Path, Path, dict]:
    path.mkdir()
    node = path / "tray.yaml"
    sidecar = path / "tray.scenarios.json"
    node.write_bytes(NODE)
    source_sha = sha256(NODE).hexdigest()
    projection = {
        "schema_version": VERSION,
        "state": "present",
        "source": {
            "kind": kind,
            "ref": "examples",
            "sha256": source_sha if kind == "specgraph_native" else "c" * 64,
        },
    }
    if kind == "specgraph_native":
        projection["native"] = [
            {
                "id": "TRAY-01",
                "steps": ["Given an empty tray", "Then the tray is empty"],
            },
        ]
    else:
        projection["gherkin_preview"] = PREVIEW
    sidecar.write_text(
        json.dumps(
            {
                "node_id": NODE_ID,
                "node_sha256": source_sha,
                "scenario_projection": projection,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return node, sidecar, projection


@pytest.mark.parametrize("kind", ["specgraph_native", "linked_gherkin"])
def test_published_scenarios_match_the_selected_node_bytes(tmp_path: Path, kind: str) -> None:
    node, _, projection = _fixture(tmp_path / "first", kind)
    provider = FileSpecGraphProvider(node.parent, runs_dir=None)
    status, detail = provider.read_spec_node(NODE_ID)
    assert status == HTTPStatus.OK
    assert detail["node_sha256"] == sha256(NODE).hexdigest()
    assert detail["scenario_projection"] == projection
    assert detail["data"] == {"id": NODE_ID, "title": "Label a tray", "kind": "spec"}
    assert "scenario_projection" not in provider.read_spec_graph()[1]["graph"]["nodes"][0]

    # Identical YAML bytes in another configured workspace do not pick up this projection.
    other = tmp_path / "second"
    other.mkdir()
    (other / node.name).write_bytes(NODE)
    assert (
        "scenario_projection" not in FileSpecGraphProvider(other, None).read_spec_node(NODE_ID)[1]
    )

    edited = NODE.replace(b"\r\n", b"\n")
    node.write_bytes(edited)
    _, stale = provider.read_spec_node(NODE_ID)
    assert stale["node_sha256"] == sha256(edited).hexdigest()
    assert stale["data"] == detail["data"]
    assert stale["scenario_projection"] == {
        "schema_version": VERSION,
        "state": "unavailable",
        "finding": {"code": "source_mismatch"},
    }


def test_node_digest_uses_the_parsed_bytes_even_if_the_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = tmp_path / "tray.yaml"
    spoofed = "f" * 64
    source = NODE + f"node_sha256: {spoofed}\n_source_sha256: {spoofed}\n_private: hide\n".encode()
    node.write_bytes(source)
    read_bytes = Path.read_bytes

    def edit_after_read(path: Path) -> bytes:
        raw = read_bytes(path)
        if path == node:
            node.write_bytes(NODE)
        return raw

    monkeypatch.setattr(Path, "read_bytes", edit_after_read)
    provider = FileSpecGraphProvider(tmp_path, runs_dir=None)
    status, detail = provider.read_spec_node(NODE_ID)
    assert status == HTTPStatus.OK
    assert detail == {
        "api_version": "v1",
        "node_id": NODE_ID,
        "data": {"id": NODE_ID, "title": "Label a tray", "kind": "spec", "node_sha256": spoofed},
        "node_sha256": sha256(source).hexdigest(),
    }


def test_duplicate_node_id_keeps_first_detail_without_asserting_a_digest(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_bytes(NODE)
    (tmp_path / "b.yaml").write_bytes(NODE.replace(b"Label a tray", b"Another task"))
    status, detail = FileSpecGraphProvider(tmp_path, None).read_spec_node(NODE_ID)
    assert status == HTTPStatus.OK
    assert detail["data"]["title"] == "Label a tray"
    assert "node_sha256" not in detail


def test_v1_digest_is_scoped_to_file_detail(tmp_path: Path) -> None:
    api = import_module("test_specspace_api_v1")
    nodes = tmp_path / "specs" / "nodes"
    nodes.mkdir(parents=True)
    node = nodes / f"{NODE_ID}.yaml"
    node.write_bytes(NODE)
    runs = tmp_path / "runs"
    api._write_product_workspace_runs(runs)
    api._write_manifest(tmp_path, [node.relative_to(tmp_path).as_posix()])
    with ExitStack() as servers:
        local, thread, base = api._start(
            tmp_path / "dialogs", spec_dir=nodes, runs_dir=runs, specgraph_dir=tmp_path
        )
        servers.callback(api._stop, local, thread)
        status, detail = api._get(f"{base}/api/v1/spec-nodes/{NODE_ID}")
        assert status == HTTPStatus.OK
        assert detail["node_sha256"] == sha256(NODE).hexdigest()
        status, candidate = api._get(
            f"{base}/api/v1/spec-nodes/candidate-spec.decision-record?workspace=team-decision-log"
        )
        assert status == HTTPStatus.OK
        assert "node_sha256" not in candidate

        static, thread, url = api._start_static(tmp_path)
        servers.callback(api._stop, static, thread)
        remote, thread, base = api._start(tmp_path / "client", artifact_base_url=url)
        servers.callback(api._stop, remote, thread)
        status, detail = api._get(f"{base}/api/v1/spec-nodes/{NODE_ID}")
        assert status == HTTPStatus.OK
        assert "node_sha256" not in detail


def test_unsafe_or_oversized_projection_leaves_raw_detail_available(
    tmp_path: Path,
) -> None:
    node, sidecar, _ = _fixture(tmp_path / "nodes", "linked_gherkin")
    provider = FileSpecGraphProvider(node.parent, runs_dir=None)
    external = tmp_path / "external.json"
    sidecar.rename(external)
    sidecar.symlink_to(external)
    status, detail = provider.read_spec_node(NODE_ID)
    assert status == HTTPStatus.OK
    assert detail["scenario_projection"]["finding"] == {"code": "invalid_selection"}
    sidecar.unlink()
    sidecar.write_bytes(b" " * (66 * 1024))
    assert provider.read_spec_node(NODE_ID)[1]["scenario_projection"]["finding"] == {
        "code": "size_limit"
    }
