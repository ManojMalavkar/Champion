# T1.4k d3plot through DPF-Core: copy the field data, no licensed operators (7 Dec 2026)

Linux 7 Dec 2026: PyDPF-Post 0.12.0 loads the d3plot, but its result calls build norm_fc / sweeping_phase_fc,
which the DPF server refused ("License check failed"); numpy on np.asarray(field.data) crashed (segmentation
fault); np.array(field.data, dtype=float, copy=True) with the maths in numpy passed without a licence.

* Template `d3plot_max_displacement` (dpf_templates.py): Model.results.displacement per output set, copy, numpy
  norm, one CSV (set, time, max_displacement, node_id). check_dpf_script and code_check clean (ansys-dpf-core
  0.16.3, ansys-dpf-post 0.12.0); from the script that PASSED on Linux.
* DPF-Core and DPF-Post rules: the template; copy field data at once, never np.asarray(field.data); licensed
  operators refused on this server: use DPF-Core readers and numpy; on "License check failed" say a licence is
  needed and do not try other licensed operators.

Tests: `tests/pydyna/test_pydyna_t14k_d3plot.py` (4).
