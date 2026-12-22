import json

import pytest
from easyeda_powertoys import EasyEDADesign, StaleDesignError
from easyeda_powertoys.candidate import (
    check_board_layout,
    route_board,
    select_candidate,
)


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "demo.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "board"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )
    (tmp_path / "p.epcb2").write_text(
        '{"type":"DOCHEAD"}||{"uuid":"p","docType":"PCB"}|'
    )
    return EasyEDADesign.from_file(path)


def test_seed_ties_and_discard(root):
    seen = []

    def trial(branch, value, rng):
        h = branch.project.source.board().pcb.atoms[0].body
        assert "v" not in h
        h["v"] = value
        seen.append((branch, rng.random()))
        return value

    a, b = [select_candidate(root, [2, None, 1, 1], trial, seed=13) for _ in range(2)]
    assert a.index == b.index == 2 and a.score == 1
    assert a.design is not b.design and a.design is seen[2][0]
    assert a.scores == (2, None, 1, 1)
    assert [x[1] for x in seen[:4]] == [x[1] for x in seen[4:]]
    assert "v" not in root.project.source.board().pcb.atoms[0].body
    for i, (d, _) in enumerate(seen):
        if i % 4 != 2:
            with pytest.raises(StaleDesignError):
                d.assert_current()


@pytest.mark.parametrize("score", [None, True, float("nan"), float("inf")])
def test_no_finite_score(root, score):
    with pytest.raises(ValueError):
        select_candidate(root, [1], lambda *a: score, seed=0)
    root.assert_current()


def test_failure_and_stale_last_trial(root):
    seen = []

    def trial(d, n, rng):
        seen.append(d)
        if n == 0:
            raise RuntimeError("stop")
        if n == 2:
            (root.project_path.parent / "unexpected").touch()
        return 1

    with pytest.raises(RuntimeError, match="stop"):
        select_candidate(root, [1, 0], trial, seed=1)
    root.assert_current()
    with pytest.raises(StaleDesignError):
        select_candidate(root, [1, 2], trial, seed=1)
    assert all(d.project is None for d in seen)
    with pytest.raises(StaleDesignError):
        route_board(root.pcb, None, net="N", out="test")
    with pytest.raises(StaleDesignError):
        check_board_layout(root.pcb, None, "s", baseline={}, task={})


def test_route_input_reaches_existing_validation(root, tmp_path):
    from easyeda_powertoys import EasyEDAError

    with pytest.raises(EasyEDAError) as caught:
        route_board(root.pcb, None, net=[], out=tmp_path / "job")
    assert caught.value.code == "INVALID_TARGET" and not (tmp_path / "job").exists()
