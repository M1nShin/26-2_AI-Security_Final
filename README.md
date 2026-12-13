# Cross-Grid Intrusion Detection: Feature Generalization & Model Reuse

This project uses the Sherlock dataset to compare cross-grid model reuse, normal-data-based input calibration, and joint training of XGBoost detectors built on common features.

## Experimental Setup

- **M1:** Trained on grid 01 only.
- **M4:** Trained on grid 02 only.
- **M5:** Jointly trained on grids 01 and 02.
- **Features:** F8 (8 base features), F11 (F8 + 3 ramp features), and A+C (normal-reference scaling + a state-change summary, 9 features).
- **Input alignment:** Apply fixed alignment parameters to the same F11 model without creating another PKL file.

Seven final PKL files are included. Model settings, feature order, and alarm thresholds are stored in `model/model_config.json`.

## Requirements

Tested with Python **3.13.9**. Install dependencies from the repository root.

```bash
pip install -r requirements.txt
```

## Usage

Download the original measurement recordings separately from the [official release](https://zenodo.org/records/15260901). `DATA_ROOT` must contain the original `01-Basic/01-Basic/` and `02-Semiurban/02-Semiurban/` directories.

```bash
# Reproduce the fixed splits
python data_split/split_dataset.py --raw-root DATA_ROOT --output-dir outputs/splits

# Generate training features and train all seven models
python model/train_models.py --data-dir outputs/splits --output-dir outputs/models

```

Retraining is optional when using the included PKL files. Expand the example below to generate prediction scores.

<details>
<summary>Prediction example: input-aligned M1-F11 on grid 02 Val</summary>

Generate features from the repository root.

```bash
python feature_generation/generate_f11.py --input outputs/splits/02_attack_val.parquet --metadata outputs/splits/02_attack_val_metadata.parquet --grid-reference feature_generation/reference/grid_02.json --input-alignment feature_generation/reference/input_alignment_02_to_01.json --output outputs/02_attack_val_F11_aligned.parquet
```

Save scores in Python/Jupyter using the same working directory.

```python
from pathlib import Path
import json
import pickle
import pandas as pd

config = json.loads(Path("model/model_config.json").read_text(encoding="utf-8-sig"))
columns = config["models"]["M1-F11"]["features"]
with open("model/models/M1-F11.pkl", "rb") as stream:
    model = pickle.load(stream)
features = pd.read_parquet("outputs/02_attack_val_F11_aligned.parquet")
predictions = features[["row_uid"]].copy()
predictions["score"] = model.predict_proba(features[columns].to_numpy(float))[:, 1]
predictions.to_parquet("outputs/predictions.parquet", index=False)
```

To use a retrained model, change the PKL path to `outputs/models/M1-F11.pkl`.

</details>

```bash
# Evaluate prediction scores against ground-truth metadata
python evaluation/evaluate.py --predictions outputs/predictions.parquet --metadata outputs/splits/02_attack_val_metadata.parquet --condition M1-F11-aligned --output-dir outputs/evaluation
```

Evaluation writes three CSV files: overall, event-level, and attack-type results. The `pr_auc` column contains Average Precision (AP). Use `--help` on each script for feature-generation, alignment, and other arguments.

## Project Structure

```text
26-2_AI-Security_Final/
├── README.md
├── requirements.txt
├── data_split/             # Split reproduction and fixed specifications
├── feature_generation/     # F8/F11/A+C extraction and input alignment
│   └── reference/          # Measurement mappings, topology, normal references, alignment
├── model/
│   ├── train_models.py
│   ├── model_config.json
│   └── models/             # Seven final PKL files
└── evaluation/             # Detection, false-alarm, and delay metrics
```

## Notes

- Preserve the relative directory structure and use new output paths.
- Exclude the first 180 seconds of context from training, normal statistics, and evaluation. Do not refit calibration parameters or reselect thresholds on Val/Eval.
- Grid 03 requires separately prepared measurement Parquet files and metadata, and inherits the fixed normal references and alignment parameters from grid 02.
- Raw measurement recordings and generated measurement/feature tables are not included. The fixed split specifications and reference files are required to run the code.

## Data Attribution and License

Eric Wagner, Lennart Bader, Konrad Wolsing, Martin Serror (2025). *Sherlock: A Dataset for Process-aware Intrusion Detection Research on Power Grid Networks.*

[Official dataset](https://zenodo.org/records/15260901) · [Dataset documentation](https://sherlock.wattson.it/) · [Data license: CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

Measurement/topology references and labels are derived from Sherlock. This project adds split assignments, context indicators, format conversion, feature calculations, and model training.
