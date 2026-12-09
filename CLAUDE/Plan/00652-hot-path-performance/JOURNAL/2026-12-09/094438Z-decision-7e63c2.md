## 09:44 · decision · —

Owner direction (teamchat 2026-12-09 09:18Z): "dont pull back on hot path performance stuff - I want us to start pushing towards dramatically increased performance and less resource usage".

Decision: nothing is dropped from this plan. H4 (daemon-side request handling), H6 (process_request outside the handlers) and H7 (\_to_snake_case in config validation) stay in scope alongside H3 and H5. Order on one branch: the CI hot-path budget first, so regressions are caught, then H3-H7 by measured impact, each measured before and after with scripts/perf/hot_path_bench.py. H2 (the secret-guard Write scan) goes last and waits for #484, which is editing secret_file_guard.py and secret_file_matching.py.
