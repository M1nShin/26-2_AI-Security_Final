# Setup, export and reproduction

## 1. Final submission export on the original machine

Extract `Sherlock_Submission.zip` to an accessible Windows folder or into WSL. Use the original WSL Ubuntu account (`msk`). Stop any active Sherlock deployment using its supervisor terminal (Ctrl+C) or its normal stop command. Allow it to finish writing evidence. The export does not stop processes or change the installation.

From WSL, enter the extracted `Sherlock_Submission` directory and run:

```bash
bash tools/export_local.sh /mnt/c/Users/User/Downloads/Sherlock_Complete_Submission.tar
```

The original lab path is `/mnt/c/Users/User/Documents/2026/2/sherlock-lab`. Set `LAB=/absolute/path` before `bash` if the lab has moved. Add additional project-owned data files or directories as absolute arguments after the output path if the training data are outside the lab. The script checks required runtime files, verifies the frozen model and original Rural recording hashes, captures Python dependency inventories and source commit IDs, and archives the actual local project trees and environments. Venvs, installed project source, dependency build files, run directories and the full Rural recording are included. Git administrative directories are excluded; source files and their local modifications are retained. Symlinks are preserved.

The final `.tar` contains the curated submission materials, a compressed local runtime archive, environment metadata and archive checksums. Temporary staging uses the native Linux home filesystem; ensure both it and the output drive have sufficient free space. The final archive may be several gigabytes or larger. Review the contents for credentials, private paths, third-party licensing and unrelated data before submitting. The export is an explicit project-tree backup, not a whole-home backup. Optional historical project directories are included when present; any missing optional directories are listed in the inventory. The original model and source files are not edited.

## 2. Integrity verification

For the extracted curated bundle, run `sha256sum -c SHA256SUMS` from its root. For the final export, extract into an empty staging directory and run `sha256sum -c SHA256SUMS` from the exported directory. The inner `runtime-local.tar.gz` uses paths relative to `/` to preserve original installation locations. Inspect `runtime-members.txt` before extracting it. On Windows, use 7-Zip or `tar` to inspect the archives.

## 3. Restore and dependency environment

Use an isolated WSL2 Ubuntu installation with native Linux storage for runtime outputs, network namespace support, Open vSwitch and the routing services used by WATTSON. Restore the local runtime archive to a staging directory first. The original paths and user account are recorded in `environment/paths.txt`. Do not overwrite a running lab or blindly extract to `/`.

The Python environments are path-dependent, particularly editable installations and native extensions. Restore their original paths or rebuild them using `environment/*-freeze.txt`, `*-pip-check.txt`, source commits, captured source trees and the matching c104 wheel. The source manifests describe the actual working dependencies. The captured operating environment used WATTSON 2.1.0, PowerOwl 0.3.0 and the corrected c104 2.3.0 build; the ML environment used NumPy 2.3.5, pandas 2.2.3, scikit-learn 1.6.1, XGBoost 3.2.0, SciPy 1.16.3 and PyArrow 21.0.0. Keep the WATTSON and ML environments separate. System package versions are recorded in `environment/debian-packages.tsv`.

V3.1 expects the existing `rural-stage6`, `rural-stage8`, `rural-stage9`, `rural-stage11`, `rural-stage13`, `rural-stage15` and `wattson-backend-stage1` trees in the lab. Its startup checks enforce exact model and validated adapter/reference hashes. The source/deployment capture contains the reconstructed scenario but is not a substitute for those installed source trees. The original full recording is identified by SHA-256 `248fda7c9484e7ca376e30c3a2b0883a700b6be74cb4a66770b3b6350e9771dc`.

## 4. Recorded demonstration and replay

Open `demo/sherlock-demo.html` in a browser for the recorded event demonstration. To rerun the actual inference adapter, use the restored local lab, ML interpreter and `sherlock-operational-eval` directory. WATTSON need not be running.

```bash
LAB=/mnt/c/Users/User/Documents/2026/2/sherlock-lab
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 \
  "$HOME/sherlock-m5-venv/bin/python" \
  "$HOME/sherlock-operational-eval/evaluate.py" \
  --lab "$LAB" --recording "$LAB/03-Rural/test.n402.state.gz" \
  --events 3 --output-dir "$HOME/sherlock-runs/replay-submission-check"
```

Choose a new output directory for each run. Expected results: 2,333 rows, 1,793 scored, two alarm activations, 157 TP, 1,096 FN, 522 TN and 18 FP. The original evaluator is also preserved in `source/experiments/sherlock-operational-eval.zip`. Do not use the replay journal as a live collector input.

## 5. Continuous live monitoring

On the restored original installation, verify no prior deployment is active, then use the V3.1 controller:

```bash
LAB=/mnt/c/Users/User/Documents/2026/2/sherlock-lab
sudo /usr/bin/python3 "$HOME/sherlock-deploy-v3.1/deploy.py" run --lab "$LAB"
```

Open `http://localhost:8765` and select Rural 03. Observe the grid, SCADA and prediction sequence, score, threshold, alarm history and component indicators. A three-minute context period precedes scoring. To stop, use Ctrl+C in the supervisor terminal or the following commands:

```bash
python3 "$HOME/sherlock-deploy-v3.1/deploy.py" status
sudo /usr/bin/python3 "$HOME/sherlock-deploy-v3.1/deploy.py" stop
python3 "$HOME/sherlock-deploy-v3.1/deploy.py" evidence
```

For D1 and D2-A experiment procedures, use the original experiment package documentation. Run only inside the isolated laboratory. Do not start a second instance while the first is running.
