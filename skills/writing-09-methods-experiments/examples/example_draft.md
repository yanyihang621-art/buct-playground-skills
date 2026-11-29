# Methods and Experiments

## Method Steps
Input batches are normalized, passed through the backbone encoder, and evaluated under identical 20-epoch schedules.

## Experimental Setup
Training used PyTorch 2.3.0 on a single NVIDIA A100 40GB GPU (`run.sh`: `python3 train.py --config config.yaml --learning-rate 3e-4 --seed 42`) with `seed` = `42`. The validation split guided checkpoint selection, while the held-out test set was reserved exclusively for final reporting.

## Parameters & Provenance
Although `config.yaml` lists a default `learning_rate` of `1e-4`, the CLI flag in `run.sh` and `train_log.txt` override it to an effective `learning_rate` = `3e-4`, with `batch_size` = `32` and `epochs` = `20`.

## Datasets & Splits
We evaluate on CIFAR-10 (version v1.0) with splits: 80/10/10 for training, validation, and testing.

## Baselines & Controls
Under the same 20-epoch budget and seed, `proposed` achieved `test_acc` = `0.916` compared with `0.884` for `baseline`, yielding a +0.032 absolute gain (+3.62% relative).

## Reproducibility & Limitations
Run `python3 train.py --config config.yaml --learning-rate 3e-4 --seed 42`. Because all runs used a single random seed (42), cross-seed variance remains unmeasured in the current materials.
