"""Profile the local auxiliary logs. Print JSON, never mutate raw data."""
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import pandas as pd


def sheet(path, columns, first):
    with ZipFile(path) as book, book.open("xl/worksheets/sheet1.xml") as stream:
        for _, row in ET.iterparse(stream):
            if not row.tag.endswith("}row"):
                continue
            if int(row.attrib["r"]) >= first:
                cells = {c.attrib["r"].rstrip("0123456789"): "".join(c.itertext()) for c in row}
                yield [cells[col] for col in columns]
            row.clear()


def profile(root):
    nist, = root.glob("Degradation Measurement*")
    hyper, = root.glob("HYPERCOG*")
    files, seen, samples, runs = {}, {}, [], []
    for path in sorted([*nist.glob("*.csv"), *hyper.glob("*.csv"), *nist.glob("*.xlsx"), *hyper.glob("*.xlsx")]):
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        record = files[path.name] = dict(sha256=digest)
        if digest in seen:
            record["duplicate_of"] = seen[digest]
            continue
        seen[digest] = path.name
        if path.parent == nist:
            if path.suffix == ".xlsx":
                deviation = np.array(list(sheet(path, "B", 3)), float).ravel()
                continue
            # Inspect structure and sampling only. No assumed joint units or tuple order.
            with path.open() as stream:
                times = np.array([float(line.split("]")[0].split("[")[1]) for line in stream])
        elif path.suffix == ".csv":
            times = pd.read_csv(path, sep=";", usecols=[0], index_col=False).iloc[:, 0].to_numpy()
        else:
            rows = sheet(path, "AEFG", 1)
            if next(rows) != ["Time (s)", "Voltage (V)", "Current (A)", "Wire Speed (m/min)"]:
                raise ValueError(path)
            values = np.array(list(rows), float)
            times = values[:, 0]
            # Positive concurrent signals, contiguous one-second averages per log.
            active = np.isfinite(values).all(axis=1) & (values > 0).all(axis=1)
            record["active"] = int(active.sum())
            frame = pd.DataFrame(values[active, 1:], columns=["V", "A", "m_min"])
            frame = frame.groupby(times[active]).mean()
            seconds = frame.groupby(np.floor(frame.index)).mean()
            samples.append(frame)
            runs.append(seconds)
        record.update(rows=len(times), median_dt=float(np.median(np.diff(times))),
                      nonincreasing=int(sum(np.diff(times) <= 0)))
    raw = pd.concat(samples)
    avg = pd.concat(runs)
    prev = pd.concat([r.shift(1).where(r.index.to_series().diff().eq(1), axis=0) for r in runs])
    return dict(files=files, nist_delta_mm=deviation.tolist(), positive_rows=len(raw),
                raw_quantiles=raw.quantile([.01, .5, .99]).to_dict(), seconds=len(avg),
                mean=avg.mean().tolist(), covariance=avg.cov().values.tolist(),
                correlation=avg.corr().values.tolist(),
                lag1=avg.reset_index(drop=True).corrwith(prev.reset_index(drop=True)).tolist())


if __name__ == "__main__":
    print(json.dumps(profile(Path("data")), indent=2, allow_nan=False))
