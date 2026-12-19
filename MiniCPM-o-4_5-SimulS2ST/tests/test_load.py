"""Offline checks for snapshot loading and its fail-closed validation."""

from pathlib import Path
import sys
from types import SimpleNamespace
import tomllib
import unittest
from unittest.mock import MagicMock, patch

from runtime.load import SPECIAL_TOKEN_IDS, load_snapshot, validate_loaded_snapshot


ROOT = Path(__file__).resolve().parents[1]
with (ROOT / "configs/reproduction.toml").open("rb") as stream:
    CONFIG = tomllib.load(stream)


def fake_processor() -> SimpleNamespace:
    token_ids = dict(SPECIAL_TOKEN_IDS)
    tokenizer = SimpleNamespace(
        is_fast=True,
        convert_tokens_to_ids=token_ids.__getitem__,
    )
    audio_processor = SimpleNamespace(sampling_rate=CONFIG["data"]["sample_rate"])
    return SimpleNamespace(tokenizer=tokenizer, audio_processor=audio_processor)


def fake_model(config: SimpleNamespace | None = None) -> SimpleNamespace:
    if config is None:
        config = SimpleNamespace(
            init_vision=False,
            init_audio=True,
            init_tts=True,
            tts_config=SimpleNamespace(
                audio_tokenizer_sample_rate=CONFIG["data"]["sample_rate"]
            ),
        )
    model = SimpleNamespace(
        config=config,
        eval=MagicMock(),
        to=MagicMock(),
        init_tts=MagicMock(),
    )
    model.to.return_value = model
    return model


class LoadTests(unittest.TestCase):
    """Keep loading pinned, offline, audio-only, and fail closed."""

    def test_load_pins_both_snapshots_and_base_assets(self) -> None:
        """The released checkpoint must not resolve codec assets by itself."""
        processor = fake_processor()
        model = fake_model()
        torch = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: True),
            bfloat16=object(),
        )
        transformers = SimpleNamespace(
            AutoProcessor=SimpleNamespace(
                from_pretrained=MagicMock(return_value=processor)
            ),
            AutoModel=SimpleNamespace(
                from_pretrained=MagicMock(return_value=model)
            ),
        )
        hub = SimpleNamespace(
            snapshot_download=MagicMock(return_value=r"C:\hf\base-snapshot")
        )
        modules = {"torch": torch, "transformers": transformers, "huggingface_hub": hub}

        with patch.dict(sys.modules, modules):
            loaded = load_snapshot("released")

        spec = CONFIG["model"]
        common = {
            "revision": spec["released_revision"],
            "trust_remote_code": True,
            "local_files_only": True,
        }
        transformers.AutoProcessor.from_pretrained.assert_called_once_with(
            spec["released"], use_fast=True, **common
        )
        transformers.AutoModel.from_pretrained.assert_called_once_with(
            spec["released"],
            init_vision=False,
            attn_implementation="sdpa",
            torch_dtype=torch.bfloat16,
            **common,
        )
        hub.snapshot_download.assert_called_once_with(
            spec["base"],
            revision=spec["base_revision"],
            allow_patterns=["assets/token2wav/*"],
            local_files_only=True,
        )
        model.init_tts.assert_called_once_with(
            model_dir=str(Path(r"C:\hf\base-snapshot") / "assets/token2wav")
        )
        self.assertEqual(loaded.revision, spec["released_revision"])
        self.assertIs(loaded.model, model)

    def test_missing_cuda_fails_before_loading(self) -> None:
        """Do not materialize a full checkpoint just to discover no CUDA device."""
        torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
        modules = {"torch": torch}
        with patch.dict(sys.modules, modules):
            with self.assertRaisesRegex(RuntimeError, "CUDA"):
                load_snapshot("base")

    def test_rejects_vision_modules(self) -> None:
        """The flag and the actual module tree must agree."""
        model = fake_model()
        model.vpm = object()
        with self.assertRaisesRegex(RuntimeError, "vision modules"):
            validate_loaded_snapshot(
                model, fake_processor(), CONFIG["data"]["sample_rate"]
            )

    def test_rejects_slow_tokenizer(self) -> None:
        """The pinned fast-tokenizer contract is part of the model identity."""
        processor = fake_processor()
        processor.tokenizer.is_fast = False
        with self.assertRaisesRegex(RuntimeError, "fast tokenizer"):
            validate_loaded_snapshot(
                fake_model(), processor, CONFIG["data"]["sample_rate"]
            )

    def test_rejects_changed_special_id(self) -> None:
        """A tokenizer vocabulary shift invalidates duplex control tokens."""
        processor = fake_processor()
        original = processor.tokenizer.convert_tokens_to_ids

        def changed(token: str) -> int:
            return 0 if token == "<|listen|>" else original(token)

        processor.tokenizer.convert_tokens_to_ids = changed
        with self.assertRaisesRegex(RuntimeError, "listen"):
            validate_loaded_snapshot(
                fake_model(), processor, CONFIG["data"]["sample_rate"]
            )

    def test_rejects_wrong_sample_rate(self) -> None:
        """Both the acoustic frontend and speech codec use the shared clock."""
        processor = fake_processor()
        processor.audio_processor.sampling_rate = 8000
        with self.assertRaisesRegex(RuntimeError, "processor sample rate"):
            validate_loaded_snapshot(
                fake_model(), processor, CONFIG["data"]["sample_rate"]
            )


if __name__ == "__main__":
    unittest.main()
