"""Exercise publication binding and failure isolation in the file detail provider."""

import json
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

    node.write_bytes(NODE.replace(b"\r\n", b"\n"))
    _, stale = provider.read_spec_node(NODE_ID)
    assert stale["scenario_projection"] == {
        "schema_version": VERSION,
        "state": "unavailable",
        "finding": {"code": "source_mismatch"},
    }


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
