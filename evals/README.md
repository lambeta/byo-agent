# Evals

`make eval` runs `evals/deterministic` offline: no network, and every test that
needs state uses a throwaway home under `tmp_path`.

The local-ontology suite is offline too (no network, tmp homes):
`test_ontology_store.py`, `test_query_engine.py`, `test_ontology_query_exec.py`,
`test_ontology_ask_local.py`, `test_ontology_manage_tools.py`,
`test_ontology_ops.py`, `test_ontology_dashboard.py`.
