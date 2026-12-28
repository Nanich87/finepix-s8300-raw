#!/usr/bin/env python3
"""Прави карта на дефектните пиксели (badpixels_s8300.txt) за конкретния апарат.

  python3 make_badpixels.py DSCO0001.RAW DSCO0002.RAW [...]

Нужни са поне два 12-битови кадъра на РАЗЛИЧНИ сцени. За дефектен се приема пиксел, който
рязко се отличава от съседите си от същия цвят в повечето кадри. Еднакви сцени (статив)
биха отбелязали като дефект и истински детайли, например звезди.
"""
import sys
from pathlib import Path

import numpy as np

import cfai2dng as core


def outliers(path):
    raw = np.fromfile(path, "<u2")
    if raw.size * 2 != core.FILE_SIZE12:
        raise ValueError(f"{path}: не е 12-битов DSCO файл")
    m = raw.reshape(core.ROWS12, core.WIDTH)[core.TOP12:].astype(np.float32)
    c = m[2:-2, 2:-2]
    near = np.stack([m[:-4, 2:-2], m[4:, 2:-2], m[2:-2, :-4], m[2:-2, 4:]])
    lo, hi = near.min(0), near.max(0)
    margin = 8 * np.sqrt(np.maximum(hi - core.BLACK12, 1) + 25) + (hi - lo)
    return (c > hi + margin) | (c < lo - margin)


def main():
    files = [Path(f) for f in sys.argv[1:]]
    if len(set(f.resolve() for f in files)) < 2:
        sys.exit(__doc__)
    if core.BADPIXELS.exists():
        sys.exit(f"{core.BADPIXELS} вече съществува. Преименувай го или го изтрий.")
    try:
        votes = sum(outliers(f).astype(np.uint8) for f in files)
    except (OSError, ValueError) as e:
        sys.exit(f"Грешка: {e}")
    rows, cols = np.where(votes >= max(2, len(files) // 2 + 1))
    with open(core.BADPIXELS, "w", encoding="utf-8") as out:
        out.write("# Дефектни пиксели: ред колона в активната област на сензора\n")
        out.writelines(f"{y + 2} {x + 2}\n" for y, x in zip(rows, cols))
    print(f"Намерени {len(rows)} дефектни пиксела -> {core.BADPIXELS}")


if __name__ == "__main__":
    main()
