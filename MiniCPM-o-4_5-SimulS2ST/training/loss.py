"""Masked text and speech losses with explicit token-count normalization."""

from dataclasses import dataclass
from math import isfinite
from typing import NamedTuple

import torch
from torch import Tensor
from torch.nn import functional


class MaskedLoss(NamedTuple):
    """An unnormalized cross-entropy sum and its number of valid labels."""

    total: Tensor
    tokens: Tensor


@dataclass(frozen=True, slots=True)
class DualBranchLoss:
    """Combined objective and per-branch means for logging and inspection."""

    loss: Tensor
    text_loss: Tensor
    speech_loss: Tensor
    text_tokens: Tensor
    speech_tokens: Tensor


def masked_cross_entropy(
    logits: Tensor, labels: Tensor, *, ignore_index: int = -100
) -> MaskedLoss:
    """Return a CE sum and valid count while excluding padding and context."""
    if logits.ndim < 2 or labels.shape != logits.shape[:-1]:
        raise ValueError("labels must match all logit dimensions except vocabulary")
    if not logits.is_floating_point():
        raise ValueError("logits must be floating point")
    if labels.dtype == torch.bool or labels.is_floating_point():
        raise ValueError("labels must use an integer index type")
    valid = labels != ignore_index
    total = functional.cross_entropy(
        logits.reshape(-1, logits.shape[-1]),
        labels.reshape(-1),
        ignore_index=ignore_index,
        reduction="sum",
    )
    return MaskedLoss(total, valid.sum())


def _distributed_scale(tokens: Tensor) -> tuple[Tensor, Tensor]:
    if torch.distributed.is_available() and torch.distributed.is_initialized():
        total = tokens.detach().clone()
        torch.distributed.all_reduce(total)
        world_size = torch.distributed.get_world_size()
        return total, tokens.new_full((), world_size)
    return tokens.detach(), tokens.new_ones(())


def dual_branch_loss(
    text_logits: Tensor,
    text_labels: Tensor,
    speech_logits: Tensor,
    speech_labels: Tensor,
    *,
    text_weight: float = 1.0,
    speech_weight: float = 0.2,
) -> DualBranchLoss:
    """Normalize each branch by global valid tokens before weighting.

    DDP averages parameter gradients over ranks, so loss values are multiplied
    by world size after normalization. Single-process callers see no scaling.
    """
    if not isfinite(text_weight) or not isfinite(speech_weight):
        raise ValueError("loss weights must be finite")
    if text_weight < 0 or speech_weight < 0:
        raise ValueError("loss weights must be non-negative")

    text = masked_cross_entropy(text_logits, text_labels)
    speech = masked_cross_entropy(speech_logits, speech_labels)
    text_global, scale = _distributed_scale(text.tokens)
    speech_global, _ = _distributed_scale(speech.tokens)
    if text_global.item() == 0 and speech_global.item() == 0:
        raise ValueError("sample has no valid text or speech labels")

    text_mean = text.total / text_global.clamp_min(1)
    speech_mean = speech.total / speech_global.clamp_min(1)
    objective = scale * (
        text_weight * text_mean + speech_weight * speech_mean
    )
    return DualBranchLoss(
        objective,
        text_mean,
        speech_mean,
        text_global,
        speech_global,
    )
