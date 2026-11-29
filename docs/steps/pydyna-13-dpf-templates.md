# T1.3.1: checked PyDPF starter script (binout energy curves)

Date: 29 Nov 2026 (overnight, user: build and push each step). Branch `track/pydyna`.

## Why

T1.3 asks for d3plot/binout scripts; verify: "a section-force or energy curve script passes
`code_check`". The DPF sub-agents wrote every script from scratch.

## What

* `champion/specialists/pydyna/dpf_templates.py`: frozen `DpfTemplate`, read-only `TEMPLATES`, SHA-256
  checked by `get` (same rules as the PyDyna templates). One template, `binout_global_energies`:
  `DataSources.set_result_file_path(binout, "binout")`, `ops.result.global_kinetic_energy`,
  `global_internal_energy`, `global_total_energy` (`data_sources` pin, `outputs.fields_container()`),
  time from `time_freq_support.time_frequencies.data`, one CSV next to the script.
* Tool `dpf_template` (right none) for DPF-Post and DPF-Core; "" lists the templates and what is not
  available: section forces (SECFORC), for which the installed ansys-dpf-core 0.16.3 has no LS-DYNA
  reader. Both instructions: use the template for energy curves; for SECFORC say there is no reader.

## Checks

`check_dpf_script` clean (0 errors, 0 warnings), `code_check` clean, every operator an LS-DYNA reader
of the installed DPF with a `data_sources` pin. Every Field / FieldsContainer / TimeFreqSupport member
used exists in ansys-dpf-core 0.16.3 (checked on the classes; `check_dpf_script` does not follow
attributes of `eval()` / output values). Not run against a binout: no DPF server on the build machine.

## Tests

`tests/pydyna/test_pydyna_dpf_templates.py` (7); mutations 5, all caught (no SHA check, not offered to
DPF-Post, no "not available", wrong operator name with a matching SHA, no rule). Serverless track
[32m[32m[1m838 passed, 5 skipped.

## Still open in T1.3

On Linux: top hits of `search_pydpf_post` for "section force from binout" (knowledge base), and a run
of the template on a real binout by the user (needs the DPF server). Contact-force and part-energy
templates after that run (field layout to confirm first).
