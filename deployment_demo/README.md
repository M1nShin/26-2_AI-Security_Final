# Sherlock project submission

Start with [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for the research overview and results.

## Contents

| Location | Contents |
|---|---|
| `demo/sherlock-demo.html` | Standalone recorded-event demonstration |
| `reports/` | Operational Replay 01, V2 and technical reports |
| `source/model/` | Original trained models, feature-generation and training code, configuration, topology references |
| `source/deployment/` | V3.1 and V2 controllers, captured scenario and adapter files, viewer packages and CCX source extract |
| `source/experiments/` | Original replay evaluator, D1/D2 experiment scripts, audit replay and historical checkpoint |
| `source/scenario/` | Rural 03 source metadata, logs, topology and experiment configuration |
| `source/reference/` | Viewer and measurement/recording references |
| `evidence/` | Replay results, live experiment journals, raw captured observations, component audit and validation evidence |
| `tools/export_local.sh` | Export of the authoritative WSL installation and full local project data |
| `SHA256SUMS` | Package file integrity manifest |

Open the HTML demonstration directly in a browser. No simulator or Python environment is needed for the default recorded-event playback. To inspect the full component evidence in the demo, extract `evidence/audit/component-evidence.jsonl.gz` and select the resulting JSONL using the demo's file picker.

The original source and evidence archives are retained as supplied. The component journal is losslessly compressed. See [SETUP.md](SETUP.md) for local export, restoration and operation. The archive prepared from shared files is the source/evidence bundle; the local export adds the installed WSL runtime, upstream source, scripts and recordings.
