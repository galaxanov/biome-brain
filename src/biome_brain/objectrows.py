"""Object rows as columns, for the classes that run into the millions.

A 20 km map without count limits asks for a few million bushes. One dict per
bush is about 700 bytes; the columns here are about 40. An ObjectRows reads
like the list of dicts it stands for (len, iteration, [i], +), so the CSV
writer and the steps that walk rows take either."""

from __future__ import annotations

import io
import os

import numpy as np

_COLS = ("x", "y", "z", "yaw", "scale", "dy")
_CHUNK = 200_000


class ObjectRows:
    """prefab (names + a code per row) and x, y, z, yaw, scale, dy columns. dy:
    metres over the ground (a rock's sink: negative), NaN for a row without."""

    __slots__ = ("names", "code", "kind", "x", "y", "z", "yaw", "scale", "dy")

    def __init__(self, names=(), code=(), x=(), y=(), z=(), yaw=(), scale=(), dy=None,
                 kind="object"):
        self.names = list(names)
        self.code = np.asarray(code, "int32")
        self.kind = kind
        for k, v in zip(_COLS, (x, y, z, yaw, scale, dy)):
            setattr(self, k, np.full(len(self.x), np.nan) if v is None else np.asarray(v, "float64"))

    @classmethod
    def from_rows(cls, rows, kind=None):
        """From any sequence of row dicts (an ObjectRows comes back as it is)."""
        if isinstance(rows, cls):
            return rows
        rows = list(rows)
        names, index = [], {}
        code = []
        for r in rows:
            p = r["prefab"]
            if p not in index:
                index[p] = len(names)
                names.append(p)
            code.append(index[p])
        return cls(names, code, *([r[k] for r in rows] for k in _COLS[:5]),
                   [np.nan if r.get("dy") is None else r["dy"] for r in rows],
                   kind=kind or (rows[0].get("kind", "object") if rows else "object"))

    def __len__(self):
        return len(self.x)

    def _row(self, i) -> dict:
        row = {"prefab": self.names[self.code[i]], "kind": self.kind,
               **{k: float(getattr(self, k)[i]) for k in _COLS[:5]}}
        if self.dy[i] == self.dy[i]:
            row["dy"] = float(self.dy[i])
        return row

    def __iter__(self):
        return (self._row(i) for i in range(len(self)))

    def take(self, index):
        """The rows of a bool mask, an index array or a slice."""
        return ObjectRows(self.names, self.code[index],
                          *(getattr(self, k)[index] for k in _COLS), kind=self.kind)

    def __getitem__(self, i):
        return self._row(i) if isinstance(i, (int, np.integer)) else self.take(i)

    def __add__(self, other):
        return concat_rows([self, ObjectRows.from_rows(other)], self)

    def __radd__(self, other):
        return ObjectRows.from_rows(other) + self

    def __eq__(self, other):
        try:
            return len(self) == len(other) and all(a == b for a, b in zip(self, other))
        except TypeError:
            return NotImplemented

    __hash__ = None

    @property
    def xz(self) -> np.ndarray:
        return np.c_[self.x, self.z]

    def csv_chunks(self):
        """The Object Import Tool lines, as objects.write_object_csv writes
        them, a block of rows at a time."""
        for a in range(0, len(self), _CHUNK):
            s = slice(a, a + _CHUNK)
            cols = (getattr(self, k)[s].tolist() for k in _COLS)
            yield "".join(
                f'"{self.names[c]}" {x:.3f} {y:.3f} {z:.3f} {w:.3f} 0 0 {sc:g}'
                + (f" {d:.2f}\n" if d == d else "\n")
                for c, x, y, z, w, sc, d in zip(self.code[s].tolist(), *cols))


def concat_rows(parts, empty=None) -> ObjectRows:
    """Many ObjectRows as one, in order, copied once."""
    parts = [p for p in parts if len(p)]
    if not parts:
        return ObjectRows() if empty is None else empty
    names, index, codes = [], {}, []
    for p in parts:
        for n in p.names:
            if n not in index:
                index[n] = len(names)
                names.append(n)
        codes.append(np.array([index[n] for n in p.names], "int32")[p.code])
    return ObjectRows(names, np.concatenate(codes),
                      *(np.concatenate([getattr(p, k) for p in parts]) for k in _COLS),
                      kind=parts[0].kind)


def read_object_csv(path: str, kind: str = "object") -> ObjectRows:
    """The rows of an object CSV (`"prefab" X Y Z Yaw Pitch Roll Scale
    [metres over the ground]`); other
    lines are skipped, a missing scale is 1. Empty when there is no file."""
    if not os.path.exists(path):
        return ObjectRows(kind=kind)
    names, index, parts = [], {}, []
    with open(path, encoding="utf-8") as f:
        while True:
            lines = f.readlines(16_000_000)
            if not lines:
                break
            code, rest, short = [], [], False
            for line in lines:
                line = line.strip()
                if not line.startswith('"'):
                    continue
                q = line.index('"', 1)
                name = line[1:q]
                if name not in index:
                    index[name] = len(names)
                    names.append(name)
                code.append(index[name])
                v = line[q + 1:].split()
                if len(v) < 7:
                    v = (v + ["0", "0", "0", "0", "0", "0"])[:6] + ["1"]
                rest.append(" ".join(v[:8]) if len(v) > 7 else " ".join(v[:7]) + " nan")
            if rest:
                parts.append((np.asarray(code, "int32"),
                              np.loadtxt(io.StringIO("\n".join(rest)), ndmin=2)))
    if not parts:
        return ObjectRows(kind=kind)
    code = np.concatenate([c for c, _v in parts])
    v = np.concatenate([a for _c, a in parts])
    return ObjectRows(names, code, v[:, 0], v[:, 1], v[:, 2], v[:, 3], v[:, 6], v[:, 7], kind=kind)
