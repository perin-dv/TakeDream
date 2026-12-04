import unittest
from unittest.mock import Mock
from media.semantic_vision import compatible_vision_identity, resolve_vision_device


class VisionDeviceTests(unittest.TestCase):
    def test_auto_prefers_working_cuda(self):
        torch = Mock()
        torch.cuda.is_available.return_value = True
        self.assertEqual(resolve_vision_device("auto", torch), "cuda")
        torch.ones.assert_called_once_with(1, device="cuda")

    def test_unavailable_or_broken_cuda_falls_back_to_cpu(self):
        torch = Mock()
        torch.cuda.is_available.return_value = False
        self.assertEqual(resolve_vision_device("auto", torch), "cpu")
        torch.cuda.is_available.return_value = True
        torch.ones.side_effect = RuntimeError("CUDA runtime unavailable")
        self.assertEqual(resolve_vision_device("auto", torch), "cpu")

    def test_explicit_cpu_never_probes_cuda(self):
        torch = Mock()
        self.assertEqual(resolve_vision_device("cpu", torch), "cpu")
        torch.cuda.is_available.assert_not_called()

    def test_cache_compatibility_does_not_hide_model_or_scoring_changes(self):
        cpu = {"name": "clip", "revision": "1", "device": "cpu",
               "backend": "transformers-clip", "scoring": "fp32"}
        cuda = {**cpu, "device": "cuda"}
        self.assertTrue(compatible_vision_identity(cpu, cuda))
        self.assertFalse(compatible_vision_identity(cpu, {**cuda, "revision": "2"}))
        self.assertFalse(compatible_vision_identity(cpu, {**cuda, "scoring": "fp16"}))


if __name__ == "__main__":
    unittest.main()
