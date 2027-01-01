"""Run from repo root with torch installed: python training/train_lines.py roll.pdf reviewed.xlsx letters.bin [--holdout]"""
import argparse
import json
from pathlib import Path
import string
import subprocess
import tempfile
import sys

import numpy as np
from openpyxl import load_workbook
import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.card_rows import grid_rows

ALPHABET = '_ .,-/' + string.digits + string.ascii_uppercase + string.ascii_lowercase
BOXES = [(260, 9, 377), (55, 34, 282), (100, 50, 282), (111, 67, 282), (43, 83, 63)]


def samples(pdf, reference):
    with tempfile.TemporaryDirectory() as folder:
        raw = Path(folder) / 'tiles'
        pages = json.loads(subprocess.check_output(
            ['node', 'training/line_samples.mjs', pdf, raw]))
        tiles = np.fromfile(raw, np.uint8).reshape(-1, 150, 380)
    metadata = []
    for cards in pages:
        active = [c for c in cards if not c['deleted']]
        for row, card in zip(grid_rows(cards)[1:], active, strict=True):
            metadata.append((row[0], len(card['lines'])))
    rows = list(load_workbook(reference, read_only=True).active.values)[1:]
    if len(rows) != len(metadata) or any(len(row) != 7 for row in rows):
        raise ValueError('Expected seven columns and one row per active card in print order')
    if any(str(row[0]) != serial for row, (serial, _) in zip(rows, metadata)):
        raise ValueError('Check serial alignment before training')
    for i, (tile, row, (_, count)) in enumerate(zip(tiles, rows, metadata)):
        for k, (left, top, right) in enumerate(BOXES, 1):
            if not row[k] or (k > 1 and count != 6):
                continue
            image = np.zeros((16, 240), np.uint8)
            image[:, 4:4+right-left] = 255 - tile[top:top+16, left:right]
            yield i, image, str(row[k])


def train(args):
    torch.set_num_threads(4)
    torch.manual_seed(123)
    ids, images, texts = zip(*samples(args.pdf, args.reference))
    x = torch.tensor(np.stack(images)).float() / 255
    labels = torch.zeros(len(texts), 48, dtype=torch.long)
    for i, s in enumerate(texts):
        labels[i, :len(s)] = torch.tensor([ALPHABET.index(c) for c in s])
    lengths = (labels != 0).sum(1)
    steps = torch.tensor([(np.where(b.max(0) > 60)[0].max()+22)//2 for b in images])
    model = nn.Sequential(
        nn.Conv1d(16, 64, 5, 2, 2), nn.BatchNorm1d(64), nn.ReLU(),
        nn.Conv1d(64, 64, 5, padding=2), nn.BatchNorm1d(64), nn.ReLU(),
        nn.Conv1d(64, 64, 3, padding=1), nn.BatchNorm1d(64), nn.ReLU(),
        nn.Conv1d(64, len(ALPHABET), 1))
    optimizer = torch.optim.AdamW(model.parameters(), lr=.004)
    train_ids = torch.tensor([i for i, n in enumerate(ids) if not args.holdout or n % 5])
    for epoch in range(151):
        if epoch in (75, 115):
            for group in optimizer.param_groups:
                group['lr'] *= .35
        for ix in train_ids[torch.randperm(len(train_ids))].split(64):
            p = model(x[ix]).log_softmax(1).permute(2, 0, 1)
            loss = nn.functional.ctc_loss(p, labels[ix], steps[ix], lengths[ix], zero_infinity=True)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
    model.eval()
    with open(args.output, 'wb') as out:
        for i in (0, 3, 6, 9):
            layer = nn.utils.fuse_conv_bn_eval(model[i], model[i+1]) if i < 9 else model[i]
            layer.bias.detach().numpy().astype('<f4').tofile(out)
            layer.weight.detach().numpy().transpose(2, 1, 0).astype('<f4').tofile(out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('pdf', 'reference', 'output'):
        parser.add_argument(key)
    parser.add_argument('--holdout', action='store_true', help='exclude every fifth voter starting at row 1')
    train(parser.parse_args())
