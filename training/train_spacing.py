"""Fit a word boundary classifier using simulated digital and OCR layouts."""
import json
from pathlib import Path
import numpy as np


def samples(seed, count):
    rng = np.random.default_rng(seed)
    boundary = rng.random(count) < .32
    scan = rng.random(count) < .5
    # Distances in units of text height, alignment support from adjacent lines.
    space = rng.normal(.24 + scan * .12, .09 + scan * .09)
    gap = np.where(boundary, rng.lognormal(.53, .71, count), space)
    support = rng.beta(np.where(boundary, 4, 1), np.where(boundary, 2, 6))
    return np.column_stack([np.ones(count), gap.clip(0, 2), support]), boundary


if __name__ == "__main__":
    x, y = samples(17, 60000)
    weights = np.zeros(3)
    for _ in range(30):
        p = 1 / (1 + np.exp(-x @ weights))
        gradient = x.T @ (p - y) + weights
        hessian = (x.T * (p * (1 - p))) @ x + np.eye(3)
        weights -= np.linalg.solve(hessian, gradient)
    dest = Path(__file__).resolve().parents[1] / 'src' / 'spacing.json'
    dest.write_text(json.dumps(weights.tolist()) + '\n')
    x, y = samples(61, 15000)
    print('Synthetic boundary accuracy', ((x @ weights > 0) == y).mean())
