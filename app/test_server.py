"""Quick checks that run inside the built image, before it is deployed."""
import unittest

import numpy as np

import model
import server


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model.load()

    def check(self, *size):
        shape = (4,) + size
        image = np.random.default_rng(1).integers(0, 1000, shape, dtype="<i2")
        mask, infer_ms = server.predict(image.tobytes(), shape)
        mask = np.frombuffer(mask, np.uint8)
        self.assertEqual(mask.size, np.prod(size))
        self.assertTrue(set(np.unique(mask)) <= {0, 1, 2, 4})
        self.assertGreater(infer_ms, 0)

    def test_small_image(self):
        self.check(64, 64, 64)

    def test_full_size_image(self):
        self.check(240, 240, 155)

    def test_wrong_shape_is_refused(self):
        for bad in ("", "4,64,64", "3,64,64,64", "4,999,64,64", "4,33,64,64"):
            with self.assertRaises(ValueError):
                server.read_shape(bad)


if __name__ == "__main__":
    unittest.main()
