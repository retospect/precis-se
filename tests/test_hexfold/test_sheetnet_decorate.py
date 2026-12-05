"""``sheetnet.decorate`` — interior H on a Net's sites (multicell slice 2,
built under molecular-workspace-code slice 2) and the ``geom.sp3.mismatch``
check that goes with it."""

from __future__ import annotations

from collections import Counter

import pytest

from hexfold import sheetnet
from hexfold.build import Net, build
from hexfold.report import Report
from hexfold.stick import stick
from precis_se.atomic.generators.hexfold_spec import (
    HYDROGENATED_TAG,
    TERMINATED_TAG,
    _block_from_net,
)

_SPEC = "hexfold 0.2\nlattice: element=C sigma=1.42\n\norigin s\ns: sheet(10,10)\n"


def _degrees(net: Net) -> Counter[int]:
    deg: Counter[int] = Counter()
    for i, j, _o in net.bonds:
        deg[i] += 1
        deg[j] += 1
    return deg


def _interior_ring(net: Net) -> tuple[int, ...]:
    deg = _degrees(net)
    return next(r for r in net.rings if len(r) == 6 and all(deg[a] == 3 for a in r))


@pytest.fixture(scope="module")
def sheet() -> Net:
    return build(_SPEC)


def test_block_records_hydrogenated_beside_terminated(sheet: Net) -> None:
    sites = list(_interior_ring(sheet))
    plain = _block_from_net(
        sheet, stick(sheet), spec=_SPEC, report=Report(), fidelity="stick"
    )
    net = sheetnet.decorate(sheet, sites, [1, -1] * 3)
    block = _block_from_net(
        net, stick(net), spec=_SPEC, report=Report(), fidelity="stick"
    )
    hyd = block.topology["hydrogenated"]
    assert hyd["count"] == len(sites)
    assert hyd["sites"] == sites
    assert hyd["face"] == [1, -1] * 3
    assert "hydrogenated" not in plain.topology
    # the edge caps are the plain block's, not the decoration's
    for key in ("count", "hosts", "closed", "trimmed", "dropped", "bare"):
        assert block.topology["terminated"][key] == plain.topology["terminated"][key]
    assert HYDROGENATED_TAG in block.tags
    assert TERMINATED_TAG in block.tags
    assert HYDROGENATED_TAG not in plain.tags
    # decoration H are bonded C-H pairwise, never the sp2 aromatic order
    kinds = {
        k
        for (i, j, _o, k) in block.bonds
        if block.elements[i] == "H" or block.elements[j] == "H"
    }
    assert kinds == {"pairwise"}
