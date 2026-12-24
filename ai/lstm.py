"""Two LSTMs, networks that read events in their order.

Run from the project folder: python -m ai.lstm
HDFS: the network learns which event usually comes next, and blocks with surprising events are
anomalies. BGL: it reads the last hours and predicts an alert in the next one, like
ai/forecast.py. Choices are made on validation; the test split only gives the final numbers.
"""

import copy
import json

import joblib
import numpy as np
import torch
from sklearn.metrics import average_precision_score
from torch import nn

from ai.anomaly import MODELS, best_threshold, evaluate, interval
from ai.datasets import REPORTS
from ai.features import PROCESSED
from ai.forecast import brier
from ai.sequences import EVENTS, unpack, windows

SEEDS = range(3)
SIZES = (16, 48)
STEPS = 1500
EPOCHS = 40
PATIENCE = 8
BATCH = 128
# Longer blocks are cut while learning (0.1% of them), never while judging.
CROP = 40
START, END = EVENTS + 1, EVENTS + 2
# Sharing work between threads costs more than it saves for networks this small.
torch.set_num_threads(1)


class NextEvent(nn.Module):
    """For each place in a block, the chance of every event to come next."""

    def __init__(self, size: int) -> None:
        super().__init__()
        self.embed = nn.Embedding(END + 1, 16, padding_idx=0)
        self.memory = nn.LSTM(16, size, batch_first=True)
        self.answer = nn.Linear(size, END + 1)

    def forward(self, events: torch.Tensor) -> torch.Tensor:
        return self.answer(self.memory(self.embed(events))[0])


class NextHour(nn.Module):
    """The chance of an alert after a window of hours, before the sigmoid."""

    def __init__(self, features: int, size: int) -> None:
        super().__init__()
        self.memory = nn.LSTM(features, size, batch_first=True)
        self.drop = nn.Dropout(0.3)
        self.answer = nn.Linear(size, 1)

    def forward(self, hours: torch.Tensor) -> torch.Tensor:
        return self.answer(self.drop(self.memory(hours)[0][:, -1])).squeeze(1)


def distinct_blocks(events: np.ndarray, offsets: np.ndarray) -> tuple[list[np.ndarray], np.ndarray]:
    """Every different sequence once, and which one each block has."""
    number: dict[bytes, int] = {}
    kept: list[np.ndarray] = []
    back = np.empty(len(offsets) - 1, np.int64)
    for block in range(len(back)):
        part = unpack(events, offsets, block)
        key = part.tobytes()
        if key not in number:
            number[key] = len(kept)
            kept.append(part)
        back[block] = number[key]
    return kept, back


def as_rows(blocks: list[np.ndarray], crop: int | None = None) -> torch.Tensor:
    """Equal rows: start, the events, end, then zeros. The end of a cut block is unknown."""
    parts = [np.concatenate([[START], block, [END]])[: crop and crop + 1] for block in blocks]
    rows = np.zeros((len(parts), max(map(len, parts))), np.int64)
    for row, part in zip(rows, parts, strict=True):
        row[: len(part)] = part
    return torch.from_numpy(rows)


def learn_order(
    blocks: list[np.ndarray], repeats: np.ndarray, size: int, seed: int = 0
) -> NextEvent:
    """Each distinct sequence is drawn as often as it occurs."""
    torch.manual_seed(seed)
    rows = as_rows(blocks, CROP)
    draws = np.random.default_rng(seed).choice(len(rows), (STEPS, BATCH), p=repeats / repeats.sum())
    model = NextEvent(size)
    optimizer = torch.optim.Adam(model.parameters(), lr=3e-3)
    for draw in torch.from_numpy(draws):
        batch = rows[draw]
        guess = model(batch[:, :-1])
        loss = nn.functional.cross_entropy(
            guess.reshape(-1, END + 1), batch[:, 1:].reshape(-1), ignore_index=0
        )
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
    return model


def surprise(model: NextEvent, blocks: list[np.ndarray]) -> dict[str, np.ndarray]:
    """How unexpected the worst event of each block was, and its events on average."""
    result = {"worst": np.empty(len(blocks)), "average": np.empty(len(blocks))}
    order = np.argsort([len(block) for block in blocks], kind="stable")
    model.eval()
    with torch.no_grad():
        for part in np.array_split(order, max(1, len(order) // 512)):
            rows = as_rows([blocks[i] for i in part])
            loss = nn.functional.cross_entropy(
                model(rows[:, :-1]).transpose(1, 2), rows[:, 1:], ignore_index=0, reduction="none"
            )
            result["worst"][part] = loss.max(dim=1).values.numpy()
            result["average"][part] = (loss.sum(dim=1) / (rows[:, 1:] > 0).sum(dim=1)).numpy()
    return result


def entry(
    score: np.ndarray, answer: np.ndarray, check: np.ndarray, test: np.ndarray, group: np.ndarray
) -> tuple[dict, float]:
    """The scores of one method, with its threshold from validation."""
    limit = best_threshold(score[check], answer[check])
    return {
        "validation": evaluate(score[check], limit, answer[check]),
        "test": evaluate(score[test], limit, answer[test])
        | {"f1_interval": interval(score[test] >= limit, answer[test], group[test])},
    }, limit


def weights(model: nn.Module) -> dict[str, np.ndarray]:
    return {key: value.numpy().copy() for key, value in model.state_dict().items()}


def find_anomalies(data: dict[str, np.ndarray]) -> tuple[dict, dict]:
    blocks, back = distinct_blocks(data["events"], data["offsets"])
    anomaly, split = data["anomaly"], data["split"]
    train, check, test = (split == name for name in ("train", "validation", "test"))
    group = np.arange(len(back)) // 1000
    report: dict = {"methods": {}}
    saved = {}
    for name, rows in (
        ("LSTM next event", train),
        ("LSTM next event, normal rows only", train & ~anomaly),
    ):
        repeats = np.bincount(back[rows], minlength=len(blocks))
        known = np.flatnonzero(repeats)
        lesson = [blocks[i] for i in known], repeats[known]
        tried, first = [], {}
        for size in SIZES:
            first[size] = learn_order(*lesson, size)
            for kind, score in surprise(first[size], blocks).items():
                quality = average_precision_score(anomaly[check], score[back][check])
                tried.append(
                    {"size": size, "score": kind, "validation_pr_auc": round(float(quality), 4)}
                )
        best = max(tried, key=lambda row: row["validation_pr_auc"])
        results = []
        for seed in SEEDS:
            model = learn_order(*lesson, best["size"], seed) if seed else first[best["size"]]
            score = surprise(model, blocks)[best["score"]][back]
            result, limit = entry(score, anomaly, check, test, group)
            results.append(result["test"])
            if seed == 0:
                options = {key: best[key] for key in ("size", "score")}
                report["methods"][name] = result | {"options": options | {"tried": tried}}
                saved[name] = {
                    "kind": "next event",
                    "weights": weights(model),
                    "options": options,
                    "threshold": limit,
                }
        report["methods"][name]["test_f1_by_seed"] = [r["f1"] for r in results]
        report["methods"][name]["test_pr_auc_by_seed"] = [r["pr_auc"] for r in results]

    # What a plain list of the normal training sequences could tell.
    unknown = ~np.isin(back, np.unique(back[train & ~anomaly]))
    report["methods"]["Rule: sequence never seen in normal training blocks"] = entry(
        unknown.astype(float), anomaly, check, test, group
    )[0]
    return report, saved


def learn_hours(
    train: tuple[np.ndarray, np.ndarray],
    check: tuple[np.ndarray, np.ndarray],
    size: int,
    seed: int = 0,
) -> tuple[NextHour, float, int]:
    """Learn until validation no longer improves, and return the best state."""
    torch.manual_seed(seed)
    inputs, answers = torch.from_numpy(train[0]), torch.from_numpy(train[1].astype(np.float32))
    model = NextHour(inputs.shape[2], size)
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3, weight_decay=1e-3)
    best, state, at = -1.0, model.state_dict(), 0
    for epoch in range(EPOCHS):
        model.train()
        for part in torch.randperm(len(inputs)).split(BATCH):
            loss = nn.functional.binary_cross_entropy_with_logits(
                model(inputs[part]), answers[part]
            )
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        quality = float(average_precision_score(check[1], chance(model, check[0])))
        if quality > best:
            best, state, at = quality, copy.deepcopy(model.state_dict()), epoch
        elif epoch - at >= PATIENCE:
            break
    model.load_state_dict(state)
    return model, best, at + 1


def chance(model: NextHour, hours: np.ndarray) -> np.ndarray:
    model.eval()
    with torch.no_grad():
        return torch.sigmoid(model(torch.from_numpy(hours))).numpy().astype(np.float64)


def predict_alerts(data: dict[str, np.ndarray], now: np.ndarray, day: np.ndarray):
    """The last hour of each split has no answer and is left out."""
    ends = data["ends"][data["alert_next"][data["ends"]] >= 0]
    answer, split = data["alert_next"][ends] == 1, data["split"][ends]
    train, check, test = (split == name for name in ("train", "validation", "test"))
    tried, results = [], []
    models = {}
    for length in (6, 24):
        hours = windows(data["values"], ends, length)
        for size in SIZES:
            model, quality, epochs = learn_hours(
                (hours[train], answer[train]), (hours[check], answer[check]), size
            )
            models[length, size] = model
            tried.append(
                {
                    "hours": length,
                    "size": size,
                    "epochs": epochs,
                    "validation_pr_auc": round(quality, 4),
                }
            )
    best = max(tried, key=lambda row: row["validation_pr_auc"])
    options = {key: best[key] for key in ("hours", "size")}
    hours = windows(data["values"], ends, best["hours"])
    report, saved = {}, {}
    for seed in SEEDS:
        model = models[best["hours"], best["size"]]
        if seed:
            model, _, _ = learn_hours(
                (hours[train], answer[train]), (hours[check], answer[check]), best["size"], seed
            )
        score = chance(model, hours)
        result, limit = entry(score, answer, check, test, day[ends])
        results.append(result["test"]["pr_auc"])
        if seed == 0:
            quiet = test & ~now[ends]
            report = result | {
                "test_after_a_quiet_hour": evaluate(score[quiet], limit, answer[quiet]),
                "options": options | {"tried": tried},
                "brier": brier(answer[test], score[test]),
            }
            saved = {
                "kind": "next hour",
                "weights": weights(model),
                "options": options,
                "threshold": limit,
                "features": data["features"].tolist(),
                "mean": data["mean"],
                "spread": data["spread"],
            }
    report["test_pr_auc_by_seed"] = results
    return {"methods": {"LSTM": report}}, {"LSTM": saved}


def restore(saved: dict) -> nn.Module:
    """Rebuild a saved network."""
    size = saved["options"]["size"]
    model = (
        NextEvent(size) if saved["kind"] == "next event" else NextHour(len(saved["features"]), size)
    )
    model.load_state_dict({key: torch.from_numpy(v) for key, v in saved["weights"].items()})
    return model


def load(name: str) -> dict[str, np.ndarray]:
    with np.load(PROCESSED / f"sequences-{name}.npz") as file:
        return dict(file)


def main() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    report = {}
    report["hdfs"], saved = find_anomalies(load("hdfs"))
    joblib.dump(saved, MODELS / "lstm-hdfs.joblib")
    bgl = load("bgl")
    report["bgl"], saved = predict_alerts(bgl, bgl["alert"] == 1, bgl["day"])
    joblib.dump(saved, MODELS / "lstm-bgl.joblib")
    text = json.dumps(report, indent=2) + "\n"
    (REPORTS / "lstm.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
