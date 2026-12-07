"""Checked PyDPF starter scripts for the DPF-Post and DPF-Core sub-agents (T1.3.1).

Same rules as the PyDyna templates (templates.py): kept as text, never imported or run by Champion;
the sub-agent reads one with ``dpf_template``, changes it for the request and checks it with
``check_dpf_script``; the user runs it (it needs a DPF server). Frozen, read-only mapping, SHA-256
of every code checked by ``get``.

Checked (tests/pydyna/test_pydyna_dpf_templates.py): ``check_dpf_script`` clean, ``code_check``
clean, every operator in ``operators`` is an LS-DYNA operator of the installed ansys-dpf-core with a
``data_sources`` pin. Not run against a real binout yet (no DPF server on the build machine).

Not available: section forces (SECFORC). ansys-dpf-core 0.16.3 has no reader for them
(find_dpf_operators finds none), so there is no template; the sub-agent says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from champion.specialists.pydyna.templates import TemplateChanged, code_sha256

PROVENANCE = ("Written for Champion T1.3.1 (29 Nov 2026) from the lookup_dpf_api records of the installed "
              "ansys-dpf-core (LS-DYNA binout readers, the DataSources / operator / fields container API) and "
              "the pattern of the DPF LS-DYNA binout example; checked statically, not run (no DPF server).")
CHECKED_WITH = ("0.16.3",)  # ansys-dpf-core versions: check_dpf_script clean


@dataclass(frozen=True)
class DpfTemplate:
    name: str
    title: str
    description: str
    code: str
    sha256: str
    operators: tuple[str, ...]  # DPF operators the code uses (lookup_dpf_api names)
    checked_with: tuple[str, ...] = CHECKED_WITH
    provenance: str = PROVENANCE


BINOUT_GLOBAL_ENERGIES = DpfTemplate(
    name="binout_global_energies",
    title="Global energy curves from a binout",
    description=("Kinetic, internal and total energy over time (glstat in the binout) with the LS-DYNA "
                 "operators of ansys-dpf-core; writes one CSV next to the script."),
    code='''"""PyDPF template: global energy curves from an LS-DYNA binout (ansys-dpf-core LS-DYNA readers).

Reads kinetic, internal and total energy (glstat in the binout) with the DPF operators
ops.result.global_kinetic_energy, global_internal_energy and global_total_energy and writes
one CSV next to this script: time, kinetic, internal, total. Change BINOUT before use.
Champion runs it with run_dpf_script (the user approves; Champion connects to its DPF server);
run by hand it needs a DPF server.
"""
import csv
from pathlib import Path

from ansys.dpf import core as dpf

BINOUT = Path("binout0000")  # the binout file of the run
OUTPUT = Path(__file__).with_suffix(".csv")

data_sources = dpf.DataSources()
data_sources.set_result_file_path(str(BINOUT), "binout")

kinetic = dpf.operators.result.global_kinetic_energy(data_sources=data_sources).outputs.fields_container()
internal = dpf.operators.result.global_internal_energy(data_sources=data_sources).outputs.fields_container()
total = dpf.operators.result.global_total_energy(data_sources=data_sources).outputs.fields_container()
# The binout's time list holds the times of all its outputs (Linux 4 Dec 2026: 2034 times, 1001 energy
# values). Each value's scoping id is its 1-based time step in that list, so its time is times[id - 1].
times = kinetic.time_freq_support.time_frequencies.data


def by_step(fields):
    field = fields[0]
    return {int(step): value for step, value in zip(field.scoping.ids, field.data)}


kinetic, internal, total = by_step(kinetic), by_step(internal), by_step(total)
with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["time", "kinetic", "internal", "total"])
    for step in sorted(kinetic):
        writer.writerow([times[step - 1], kinetic[step], internal.get(step, ""), total.get(step, "")])
print(f"wrote {OUTPUT}")
''',
    sha256="9f587e78e9fc11efa6bd620cf8fae30ff6b895e6f8b192ccab98110a6cbe3ef6",  # 4 Dec 2026: time by scoping id
    operators=("ops.result.global_kinetic_energy", "ops.result.global_internal_energy",
               "ops.result.global_total_energy"),
)

D3PLOT_MAX_DISPLACEMENT = DpfTemplate(
    name="d3plot_max_displacement",
    title="Largest nodal displacement per output set of a d3plot",
    description=("Max nodal displacement and its node for every output set of a d3plot, read with the DPF-Core "
                 "result reader and computed with numpy (no licensed operator); writes one CSV next to the script."),
    code='''"""PyDPF template: largest nodal displacement per output set of an LS-DYNA d3plot (ansys-dpf-core readers).

Reads the nodal displacement of every output set with the DPF-Core result reader (Model.results.displacement)
and writes one CSV next to this script: set, time, max_displacement, node_id. The norm is computed with
numpy on a copy of the field data: no PyDPF-Post result call and no DPF math operator, so no DPF licence is
needed. Change D3PLOT before use. Champion runs it with run_dpf_script (the user approves; Champion connects
to its DPF server); run by hand it needs a DPF server.
"""
import csv
from pathlib import Path

import numpy as np
from ansys.dpf import core as dpf

D3PLOT = Path("d3plot")  # the d3plot file of the run
OUTPUT = Path(__file__).with_suffix(".csv")

data_sources = dpf.DataSources()
data_sources.set_result_file_path(str(D3PLOT), "d3plot")
model = dpf.Model(data_sources)
support = model.metadata.time_freq_support
times = support.time_frequencies.data

with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["set", "time", "max_displacement", "node_id"])
    for set_id in range(1, support.n_sets + 1):
        fields = model.results.displacement(time_scoping=[set_id]).eval()
        best, node = 0.0, None
        for k in range(len(fields)):
            field = fields[k]
            # Copy at once (Linux 7 Dec 2026: numpy on a view of the DPF data crashed, segmentation fault).
            data = np.array(field.data, dtype=float, copy=True).reshape(-1, 3)
            if data.size == 0:
                continue
            norms = np.sqrt((data * data).sum(axis=1))
            i = int(np.argmax(norms))
            if norms[i] >= best:
                best, node = float(norms[i]), int(field.scoping.ids[i])
        writer.writerow([set_id, float(times[set_id - 1]), best, node])
print(f"wrote {OUTPUT}")
''',
    sha256="f1dabf896d6450af8c9c8b015054dffb9e4e64a5f186aafb2e2df534fa323916",  # T1.4k, 7 Dec 2026
    operators=("ops.result.displacement",),
    provenance=("Written for Champion T1.4k (7 Dec 2026) from d3plot_disp.py, run on Linux 7 Dec 2026 on a real "
                "d3plot (201110 nodes, 10 sets): Run PASSED with DPF Server 2026 R1 without a DPF licence."),
)

TEMPLATES = MappingProxyType({t.name: t for t in (BINOUT_GLOBAL_ENERGIES, D3PLOT_MAX_DISPLACEMENT)})
NOT_AVAILABLE = {"section force": "ansys-dpf-core 0.16.3 has no LS-DYNA reader for section forces (SECFORC)"}


def get(name: str) -> DpfTemplate:
    key = (name or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key not in TEMPLATES:
        raise KeyError(f"no PyDPF template {name!r}; templates: {', '.join(TEMPLATES)}")
    found = TEMPLATES[key]
    if code_sha256(found.code) != found.sha256:
        raise TemplateChanged(f"template {found.name} does not match its recorded SHA-256; it was changed "
                              "without being checked again")
    return found


def listing() -> list[dict]:
    return [{"name": t.name, "title": t.title, "description": t.description, "operators": list(t.operators),
             "checked_with": list(t.checked_with)} for t in TEMPLATES.values()]
