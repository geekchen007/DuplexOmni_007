# Open-source references

These repositories were shallow-cloned as implementation references. They are
not vendored into the product build and have not been modified.

| Local directory | Pinned commit | License | Primary role |
| --- | --- | --- | --- |
| `DuplexOmni/` | `33bfba1` | Apache-2.0 | End-to-end synthetic data DAG, TTS/alignment, parquet, Mimi codec and noise |
| `duplexgen-code/` | `9b026ac` | Apache-2.0 | Spoken-style conversion, word-level decision slots, turn-taking prediction and preference annotations |
| `DuplexChat/` | `f798f31` | MIT | Two-speaker reconstruction, diarization, separation, resumable sharded ingestion |
| `Easy-Turn/` | `fe175ea` | Apache-2.0 | Acoustic plus linguistic turn-state model and training/inference baseline |

Important boundaries:

- DuplexGen code is Apache-2.0, but its released data inherits the upstream
  source-dataset licenses. Chatterbox is MIT.
- DuplexChat's MIT license does not grant rights to the original podcast audio.
- DuplexOmni includes adapted upstream vLLM, ms-swift and Megatron code with
  their own license obligations.
- Model weights, checkpoints and large datasets were not downloaded. Several
  require explicit paths or gated access.

To refresh a reference:

```powershell
git -C opensource/DuplexOmni pull --ff-only
git -C opensource/duplexgen-code pull --ff-only
git -C opensource/DuplexChat pull --ff-only
git -C opensource/Easy-Turn pull --ff-only
```

Pin commits before production integration. Do not run scripts directly against
private paths or credentials from these upstream repositories.
