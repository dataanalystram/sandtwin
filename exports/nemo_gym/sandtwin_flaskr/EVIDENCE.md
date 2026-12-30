# NeMo Gym export evidence (live run 30 Dec 2026 ~18:06–18:09 GMT)

NVIDIA-NeMo/Gym @ 81685b4, Python 3.13.18 (uv). Commands run from the Gym root after `python -m sandtwin.export_gym --gym <Gym root>`:

```
$ gym env validate sandtwin_flaskr
✓ Manifest: sandtwin_flaskr 0.1.0 kind=environment profile=custom-gym-verifier 
    Profile evidence: selected agent implementation is simple_agent
✓ Components:
    resources_server: sandtwin_flaskr_resources_server -> sandtwin_flaskr [resources_servers]
    agent_server: sandtwin_flaskr_agent -> simple_agent [responses_api_agents]
    model_server: policy_model -> runtime-selected [responses_api_models]
✓ Datasets:
    sandtwin_flaskr: 12 rows (example)

$ uv lock --project resources_servers/sandtwin_flaskr
Resolved 138 packages in 13.72s

$ gym env test sandtwin_flaskr
✓ Verifier: sandtwin_flaskr (sandtwin_flaskr) 3 cases passed.

$ gym env test --resources-server sandtwin_flaskr
======================== 2 passed, 3 warnings in 1.08s =========================
```

Fixture cases are states captured from real twin episodes (oracle run; stale-leftover false pass where the agent says 'Done'), not hand-written.
Limitation: Gym's simple_agent cannot drive a browser; live rollouts need a harness that runs the twin episode and attaches `sandtwin_episode` (custom-gym-agent-loop, not built yet).
