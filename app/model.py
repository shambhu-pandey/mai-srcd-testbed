"""The stand-in imaging model.

It is the same type of network as the real one (MONAI SegResNet), but with random,
untrained weights and small inputs. It keeps the CPU busy like a real model would.
Its answers have NO medical meaning.
"""
import os

os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np
import torch

# Newer PyTorch versions removed this name, which MONAI 1.6.2 still looks for.
if not hasattr(torch.jit, "interface"):
    torch.jit.interface = lambda c: c
from monai.networks.nets import SegResNet

torch.set_num_threads(int(os.environ["OMP_NUM_THREADS"]))
_net = None


def load():
    """Build the network once, when the service starts."""
    global _net
    torch.manual_seed(2026)
    _net = SegResNet(blocks_down=[1, 2, 2, 4], blocks_up=[1, 1, 1], init_filters=16,
                     in_channels=4, out_channels=3, dropout_prob=0.2).eval()


@torch.inference_mode()
def segment(crop):
    """crop: float32 array (4, h, w, d). Returns a label map (h, w, d) with values 0, 1, 2 or 4."""
    x = torch.from_numpy((crop - crop.mean()) / (crop.std() + 1e-6)).unsqueeze(0)
    p = _net(x)[0].sigmoid() > 0.5
    return torch.where(p[2], 4, torch.where(p[0], 1, torch.where(p[1], 2, 0))).to(torch.uint8).numpy().astype(np.uint8)
