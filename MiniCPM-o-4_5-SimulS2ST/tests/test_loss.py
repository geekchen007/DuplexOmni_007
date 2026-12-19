"""CPU checks for masking, normalization, and gradients in both branches."""

import unittest

import torch
from torch.nn import functional

from training.loss import dual_branch_loss, masked_cross_entropy


class LossTests(unittest.TestCase):
    """Make padding, empty branches, and parameter gradients observable."""

    def test_masked_sum_ignores_context_and_padding(self) -> None:
        """Only labels other than -100 contribute tokens or loss."""
        logits = torch.tensor(
            [[[0.2, 0.8, -0.1], [0.4, 0.1, 0.2], [-0.3, 0.0, 0.7]]]
        )
        labels = torch.tensor([[2, -100, 0]])
        result = masked_cross_entropy(logits, labels)
        expected = functional.cross_entropy(
            logits[0, [0, 2]], torch.tensor([2, 0]), reduction="sum"
        )
        self.assertEqual(result.tokens.item(), 2)
        torch.testing.assert_close(result.total, expected)

    def test_dual_loss_normalizes_each_branch(self) -> None:
        """Unequal valid counts do not change their configured branch weights."""
        text_logits = torch.tensor(
            [[[0.2, 0.8, -0.1], [0.4, 0.1, 0.2], [-0.3, 0.0, 0.7]]],
            requires_grad=True,
        )
        speech_logits = torch.tensor(
            [[[0.3, -0.2], [0.0, 0.9], [0.7, 0.1]]],
            requires_grad=True,
        )
        result = dual_branch_loss(
            text_logits,
            torch.tensor([[2, -100, 0]]),
            speech_logits,
            torch.tensor([[1, 0, -100]]),
        )
        expected_text = functional.cross_entropy(
            text_logits[0, [0, 2]], torch.tensor([2, 0]), reduction="mean"
        )
        expected_speech = functional.cross_entropy(
            speech_logits[0, [0, 1]], torch.tensor([1, 0]), reduction="mean"
        )
        torch.testing.assert_close(result.text_loss, expected_text)
        torch.testing.assert_close(result.speech_loss, expected_speech)
        torch.testing.assert_close(
            result.loss, expected_text + 0.2 * expected_speech
        )
        self.assertEqual(result.text_tokens.item(), 2)
        self.assertEqual(result.speech_tokens.item(), 2)

    def test_empty_speech_branch_adds_zero_and_no_gradient(self) -> None:
        """A missing speech target must not create NaN or train the speech head."""
        text_logits = torch.tensor(
            [[[0.1, 0.2], [0.3, 0.4]]], requires_grad=True
        )
        speech_logits = torch.tensor(
            [[[0.5, -0.1], [0.2, 0.7]]], requires_grad=True
        )
        result = dual_branch_loss(
            text_logits,
            torch.tensor([[0, 1]]),
            speech_logits,
            torch.tensor([[-100, -100]]),
        )
        result.loss.backward()

        self.assertTrue(torch.isfinite(result.loss))
        self.assertEqual(result.speech_loss.item(), 0.0)
        self.assertEqual(result.speech_tokens.item(), 0)
        self.assertIsNotNone(speech_logits.grad)
        self.assertEqual(speech_logits.grad.abs().sum().item(), 0.0)
        self.assertGreater(text_logits.grad.abs().sum().item(), 0.0)

    def test_rejects_sample_without_supervision(self) -> None:
        """An all-ignored sample is a data error rather than a zero step."""
        logits = torch.zeros(1, 2, 2)
        labels = torch.full((1, 2), -100)
        with self.assertRaisesRegex(ValueError, "no valid"):
            dual_branch_loss(logits, labels, logits, labels)

    def test_rejects_bad_shape_and_weight(self) -> None:
        """Malformed tensors and non-finite weights fail before training."""
        with self.assertRaisesRegex(ValueError, "labels"):
            masked_cross_entropy(torch.zeros(2, 3, 4), torch.zeros(2, 3))
        logits = torch.zeros(1, 2, 2)
        labels = torch.zeros(1, 2, dtype=torch.long)
        with self.assertRaisesRegex(ValueError, "finite"):
            dual_branch_loss(
                logits,
                labels,
                logits,
                labels,
                text_weight=float("nan"),
            )


if __name__ == "__main__":
    unittest.main()
