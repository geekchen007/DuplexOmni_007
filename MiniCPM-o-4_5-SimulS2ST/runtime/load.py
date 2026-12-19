"""Load the two pinned MiniCPM-o snapshots without network fallback."""

from dataclasses import dataclass
from pathlib import Path
import tomllib
from typing import Any, Literal


ROOT = Path(__file__).resolve().parents[1]
SPECIAL_TOKEN_IDS = {
    "<|endoftext|>": 151643,
    "<|im_start|>": 151644,
    "<|im_end|>": 151645,
    "<|audio_start|>": 151697,
    "<|audio|>": 151698,
    "<|audio_end|>": 151699,
    "<|spk_bos|>": 151700,
    "<|spk|>": 151701,
    "<|spk_eos|>": 151702,
    "<|tts_bos|>": 151703,
    "<|tts_eos|>": 151704,
    "<|listen|>": 151705,
    "<|speak|>": 151706,
    "<|interrupt|>": 151707,
    "<|chunk_eos|>": 151718,
    "<|chunk_bos|>": 151719,
    "<|chunk_tts_bos|>": 151720,
    "<|chunk_tts_eos|>": 151721,
    "<|tts_pad|>": 151722,
}


@dataclass(frozen=True, slots=True)
class LoadedSnapshot:
    """A validated model snapshot and the processor used at its boundary."""

    kind: Literal["base", "released"]
    repo: str
    revision: str
    processor: Any
    model: Any


def _snapshot_spec(
    kind: Literal["base", "released"], config_path: Path
) -> tuple[str, str, int]:
    with config_path.open("rb") as stream:
        config = tomllib.load(stream)
    keys = {
        "base": ("base", "base_revision"),
        "released": ("released", "released_revision"),
    }
    try:
        repo_key, revision_key = keys[kind]
    except KeyError as error:
        raise ValueError(f"unknown snapshot kind: {kind}") from error
    return (
        config["model"][repo_key],
        config["model"][revision_key],
        int(config["data"]["sample_rate"]),
    )


def validate_loaded_snapshot(model: Any, processor: Any, sample_rate: int) -> None:
    """Reject a model or processor whose output contract differs from the plan."""
    config = model.config
    if getattr(config, "init_vision", None) is not False:
        raise RuntimeError("vision branch is enabled")
    if hasattr(model, "vpm") or hasattr(model, "resampler"):
        raise RuntimeError("vision modules were materialized")
    if getattr(config, "init_audio", None) is not True:
        raise RuntimeError("audio input branch is not initialized")
    if getattr(config, "init_tts", None) is not True:
        raise RuntimeError("speech output branch is not initialized")

    tts_config = getattr(config, "tts_config", None)
    if getattr(tts_config, "audio_tokenizer_sample_rate", None) != sample_rate:
        raise RuntimeError("speech codec sample rate differs from the experiment")
    audio_processor = getattr(processor, "audio_processor", None)
    if getattr(audio_processor, "sampling_rate", None) != sample_rate:
        raise RuntimeError("audio processor sample rate differs from the experiment")

    tokenizer = getattr(processor, "tokenizer", None)
    if getattr(tokenizer, "is_fast", False) is not True:
        raise RuntimeError("a fast tokenizer is required")
    for token, expected in SPECIAL_TOKEN_IDS.items():
        actual = tokenizer.convert_tokens_to_ids(token)
        if actual != expected:
            raise RuntimeError(
                f"special token mismatch for {token}: expected {expected}, got {actual}"
            )


def load_snapshot(
    kind: Literal["base", "released"],
    *,
    device: str = "cuda",
    config_path: Path = ROOT / "configs/reproduction.toml",
    local_files_only: bool = True,
) -> LoadedSnapshot:
    """Load one cached revision, then attach token2wav from the pinned base cache."""
    repo, revision, sample_rate = _snapshot_spec(kind, config_path)
    base_repo, base_revision, _ = _snapshot_spec("base", config_path)

    import torch

    if device.startswith("cuda") and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is not available")

    from huggingface_hub import snapshot_download
    from transformers import AutoModel, AutoProcessor

    common = {
        "revision": revision,
        "trust_remote_code": True,
        "local_files_only": local_files_only,
    }
    processor = AutoProcessor.from_pretrained(repo, use_fast=True, **common)
    model = AutoModel.from_pretrained(
        repo,
        init_vision=False,
        attn_implementation="sdpa",
        torch_dtype=torch.bfloat16,
        **common,
    )
    validate_loaded_snapshot(model, processor, sample_rate)

    model.eval()
    model = model.to(device)
    base_dir = snapshot_download(
        base_repo,
        revision=base_revision,
        allow_patterns=["assets/token2wav/*"],
        local_files_only=local_files_only,
    )
    model.init_tts(model_dir=str(Path(base_dir) / "assets/token2wav"))
    return LoadedSnapshot(kind, repo, revision, processor, model)
