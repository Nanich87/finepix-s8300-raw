#!/usr/bin/env python3
"""cfai2dng - превръща RAW файловете от скритото меню на Fujifilm FinePix S8300 в DNG.

  DSCOnnnn.RAW  12 бита, линейни (Take12BitCCDRawImage) - най-доброто качество
  CFAInnnn.RAW  8 бита с тонова крива (SAVE опциите в DEBUG)

  python3 cfai2dng.py                 всички DSCO*.RAW и CFAI*.RAW в текущата папка
  python3 cfai2dng.py ПАПКА ФАЙЛ ...   избрани папки/файлове
  -o ПАПКА   къде да запише DNG файловете (по подразбиране: до оригинала)
  -f         презаписва вече съществуващи DNG

Ако до RAW-а има DSCFnnnn.JPG, от него се вземат EXIF данните, а за CFAI и балансът на
бялото. JPG-ът към 12-битов кадър излиза с развалени цветове, затова за DSCO се ползва
фиксиран дневен баланс. Дефектните пиксели се поправят по badpixels_s8300.txt (само DSCO).
Оригиналните файлове не се променят. Изисква numpy и Pillow.
"""
import argparse, re, struct, sys
from pathlib import Path
import numpy as np
from PIL import Image

WIDTH, ROWS, HEADER = 4608, 3475, 103240
FILE_SIZE = HEADER + WIDTH * ROWS
HEIGHT = 3474                       # четен брой редове; мозайка GBRG

# 12-битов файл: 3492 реда uint16 LE, първите 17 са черна рамка; от ред 18 мозайката е RGGB
ROWS12, TOP12, BLACK12, WHITE12 = 3492, 18, 128, 4094
FILE_SIZE12 = WIDTH * ROWS12 * 2
DAYLIGHT_NEUTRAL12 = np.array([0.667, 1.0, 0.468])
BADPIXELS = Path(__file__).resolve().with_name("badpixels_s8300.txt")

# Крива 8 бита -> линейни нива (x2), възстановена от хистограмата и шума на реален кадър.
# До ~200 е отчетена от данните, над това е екстраполирана.
LUT2 = np.array([
    0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 34, 36, 38, 40, 42, 44, 46,
    48, 50, 52, 54, 56, 58, 60, 62, 64, 66, 68, 70, 72, 74, 76, 78, 80, 82, 84, 86, 88, 90, 92,
    94, 96, 98, 100, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120, 122, 124, 126, 128, 130,
    132, 134, 136, 138, 140, 142, 144, 146, 148, 150, 152, 154, 157, 160, 162, 164, 166, 168,
    171, 174, 176, 178, 181, 184, 186, 189, 192, 195, 198, 200, 203, 206, 209, 212, 215, 218,
    221, 225, 228, 231, 235, 238, 241, 245, 249, 252, 255, 259, 263, 267, 271, 275, 279, 283,
    287, 291, 295, 299, 303, 308, 313, 317, 321, 326, 331, 335, 340, 345, 350, 355, 360, 366,
    371, 376, 382, 387, 392, 398, 404, 410, 416, 422, 428, 434, 440, 446, 453, 460, 466, 473,
    480, 487, 494, 501, 508, 515, 523, 531, 539, 546, 553, 561, 570, 579, 587, 595, 603, 612,
    621, 630, 639, 648, 658, 668, 677, 686, 696, 706, 716, 727, 738, 748, 759, 770, 781, 793,
    804, 815, 827, 839, 851, 863, 876, 889, 901, 913, 926, 939, 953, 966, 980, 993, 1007, 1021,
    1036, 1050, 1064, 1079, 1094, 1109, 1125, 1140, 1156, 1172, 1188, 1204, 1220, 1237, 1254,
    1271, 1288, 1305, 1323, 1341, 1359, 1377, 1395, 1414, 1433, 1452, 1471, 1491, 1511, 1531,
    1551, 1571, 1592, 1613, 1634, 1656, 1677, 1699, 1721, 1744, 1766, 1789, 1813, 1836, 1860,
    1884
])
SCALE = 16                          # LUT2 * 16 се побира в 16 бита
LUT = (LUT2 * SCALE).astype("<u2")
WHITE = int(LUT[255])

# Приблизителна калибрация по JPG-а на апарата (XYZ D65 -> камера)
COLOR_MATRIX = np.array([[1.0687, -0.1609, -0.1265],
                         [-0.0958, 0.9724, 0.1089],
                         [0.0558, 0.0783, 0.2686]])
DEFAULT_NEUTRAL = np.array([0.7172, 1.0, 0.4238])
CAMWB_TO_SRGB = np.array([[2.106, -1.093, -0.013],
                          [-0.494, 1.891, -0.397],
                          [-0.152, -0.572, 1.724]])


def neutral_from_jpeg(stored, jpg):
    """Баланс на бялото: сравнява RAW с JPG в централната част на кадъра."""
    j = np.asarray(jpg.convert("RGB"), dtype=np.float32) / 255
    if j.shape != (3456, 4608, 3):
        return None
    j = np.where(j <= .04045, j / 12.92, ((j + .055) / 1.055) ** 2.4)
    n = 64
    ys, xs = slice(12 * n, 42 * n), slice(18 * n, 54 * n)
    shape = (30, n, 36, n)
    jb = j[ys, xs].reshape(shape + (3,)).mean((1, 3))
    s = stored[ys, xs]
    lin = LUT[s].astype(np.float32)
    avg = lambda a: a.reshape(30, n // 2, 36, n // 2).mean((1, 3))
    cam = np.stack([avg(lin[1::2, 0::2]),
                    (avg(lin[0::2, 0::2]) + avg(lin[1::2, 1::2])) / 2,
                    avg(lin[0::2, 1::2])], -1)
    clipped = (s == 255).reshape(shape).mean((1, 3))
    wb = jb @ np.linalg.inv(CAMWB_TO_SRGB).T
    ok = ((clipped < .001) & (jb.max(-1) < .8) & (jb.mean(-1) > .015)
          & (jb.max(-1) - jb.min(-1) < .35 * jb.max(-1)) & (wb.min(-1) > .005))
    if ok.sum() < 30:
        return None
    r = cam[ok] / wb[ok]
    r = np.median(r / r[:, 1:2], axis=0)
    return r if np.all((r > .15) & (r < 2.5)) else None


def fix_bad_pixels(img):
    """Заменя известните дефектни пиксели с медианата на здравите съседи от същия цвят."""
    if not BADPIXELS.exists():
        return 0
    bad = np.loadtxt(BADPIXELS, dtype=int, ndmin=2)
    known = set(map(tuple, bad.tolist()))
    h, w = img.shape
    for y, x in known:
        near = [img[a, b] for a, b in ((y - 2, x), (y + 2, x), (y, x - 2), (y, x + 2))
                if 0 <= a < h and 0 <= b < w and (a, b) not in known]
        if near:
            img[y, x] = int(np.median(near))
    return len(known)


SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 10: 8}


def entry(tag, typ, val):
    if typ == 2:
        data = val.encode("ascii", "replace") + b"\0"
    elif typ in (1, 7):
        data = bytes(val)
    elif typ in (3, 4):
        data = struct.pack("<%d%s" % (len(val), "H" if typ == 3 else "I"), *val)
    else:
        data = b"".join(struct.pack("<II" if typ == 5 else "<ii", *v) for v in val)
    return tag, typ, len(data) // SIZES[typ], data


def ifd_bytes(entries, start):
    """Сериализира IFD на отместване start; дългите стойности са веднага след него."""
    entries = sorted(entries)
    pos = start + 2 + 12 * len(entries) + 4
    head, extra = struct.pack("<H", len(entries)), b""
    for tag, typ, count, data in entries:
        head += struct.pack("<HHI", tag, typ, count)
        if len(data) <= 4:
            head += data.ljust(4, b"\0")
        else:
            head += struct.pack("<I", pos + len(extra))
            extra += data + b"\0" * (len(data) % 2)
    return head + struct.pack("<I", 0) + extra


def rational(v, den=10000):
    if hasattr(v, "numerator") and hasattr(v, "denominator") and v.denominator:
        return int(v.numerator), int(v.denominator)
    return int(round(float(v) * den)), den


def exif_entries(jpg):
    ex = jpg.getexif()
    sub = ex.get_ifd(0x8769)
    out = []
    for tag, typ in ((33434, 5), (33437, 5), (37386, 5), (37380, 10),
                     (34850, 3), (34855, 3), (37383, 3), (37385, 3), (41989, 3)):
        v = sub.get(tag)
        if v is None:
            continue
        try:
            if typ == 3:
                v = v if isinstance(v, tuple) else (v,)
                out.append(entry(tag, 3, [int(x) for x in v]))
            else:
                out.append(entry(tag, typ, [rational(v)]))
        except (TypeError, ValueError, struct.error, ZeroDivisionError):
            pass
    for tag in (36867, 36868):
        if isinstance(sub.get(tag), str):
            out.append(entry(tag, 2, sub[tag].strip("\0 ")))
    if out:
        out.append(entry(36864, 7, b"0230"))
    return out, ex.get(274, 1), ex.get(306)


def convert(src, dst):
    size = src.stat().st_size
    is12 = size == FILE_SIZE12
    if not is12 and size != FILE_SIZE:
        raise ValueError(f"непознат размер {size} (очаквах {FILE_SIZE12} или {FILE_SIZE})")
    raw = src.read_bytes()
    if is12:
        full = np.frombuffer(raw, "<u2").reshape(ROWS12, WIDTH)
        if full.max() > 4095 or abs(np.median(full[:16]) - BLACK12) > 40:
            raise ValueError("не прилича на 12-битов RAW от S8300")
        stored = full[TOP12:].copy()
        note = f", поправени пиксели: {fix_bad_pixels(stored)}"
        cfa, black, white, default = [0, 1, 1, 2], BLACK12, WHITE12, DAYLIGHT_NEUTRAL12
    else:
        if raw[32:40] != b"FujiFilm":
            raise ValueError("липсва сигнатурата FujiFilm")
        stored = np.frombuffer(raw, np.uint8, WIDTH * HEIGHT, HEADER).reshape(HEIGHT, WIDTH)
        note = ""
        cfa, black, white, default = [1, 2, 0, 1], 0, WHITE, DEFAULT_NEUTRAL

    exif, orientation, date, neutral, wb = [], 1, None, None, "дневен" if is12 else "по подразбиране"
    num = re.search(r"(\d{4})$", src.stem)
    jpgs = [p for p in src.parent.iterdir()
            if num and p.name.upper() == f"DSCF{num[1]}.JPG"]
    if jpgs:
        try:
            with Image.open(jpgs[0]) as im:
                exif, orientation, date = exif_entries(im)
                neutral = None if is12 else neutral_from_jpeg(stored, im)
        except OSError as e:
            print(f"  внимание: {jpgs[0].name} не се чете ({e})", file=sys.stderr)
    if neutral is None:
        neutral = default
    else:
        wb = "от " + jpgs[0].name

    pixels = (stored.astype("<u2") if is12 else LUT[stored]).tobytes()
    if orientation not in range(1, 9):
        orientation = 1

    def main_ifd(strip, exif_at):
        e = [entry(254, 4, [0]), entry(256, 4, [WIDTH]), entry(257, 4, [HEIGHT]),
             entry(258, 3, [16]), entry(259, 3, [1]), entry(262, 3, [32803]),
             entry(271, 2, "FUJIFILM"), entry(272, 2, "FinePix S8300"),
             entry(273, 4, [strip]), entry(274, 3, [orientation]), entry(277, 3, [1]),
             entry(278, 4, [HEIGHT]), entry(279, 4, [len(pixels)]), entry(284, 3, [1]),
             entry(305, 2, "cfai2dng"),
             entry(33421, 3, [2, 2]), entry(33422, 1, cfa),
             entry(50706, 1, [1, 4, 0, 0]), entry(50707, 1, [1, 1, 0, 0]),
             entry(50708, 2, "Fujifilm FinePix S8300"),
             entry(50714, 3, [black]), entry(50717, 4, [white]),
             entry(50721, 10, [rational(v) for v in COLOR_MATRIX.ravel()]),
             entry(50728, 5, [rational(float(v)) for v in neutral]),
             entry(50778, 3, [21])]                                        # D65
        if isinstance(date, str):
            e.append(entry(306, 2, date.strip("\0 ")))
        if exif:
            e.append(entry(34665, 4, [exif_at]))
        return ifd_bytes(e, 8)

    exif_at = 8 + len(main_ifd(0, 0))
    exif_blob = ifd_bytes(exif, exif_at) if exif else b""
    strip = (exif_at + len(exif_blob) + 15) // 16 * 16
    blob = b"II*\0" + struct.pack("<I", 8) + main_ifd(strip, exif_at) + exif_blob
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_bytes(blob.ljust(strip, b"\0") + pixels)
    tmp.replace(dst)
    return wb + note


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", type=Path, default=[Path(".")])
    ap.add_argument("-o", "--output", type=Path)
    ap.add_argument("-f", "--force", action="store_true")
    a = ap.parse_args()
    files, bad = [], 0
    for p in a.paths:
        if p.is_dir():
            files += sorted(q for q in p.iterdir()
                            if re.fullmatch(r"(CFAI|DSCO)\d{4}\.RAW", q.name, re.I))
        else:
            files.append(p)
    if not files:
        sys.exit("Няма намерени DSCO*.RAW или CFAI*.RAW файлове.")
    if a.output:
        a.output.mkdir(parents=True, exist_ok=True)
    for f in files:
        dst = (a.output or f.parent) / (f.stem + ".dng")
        if dst.exists() and not a.force:
            print(f"{f.name}: пропуснат, {dst} вече съществува (-f за презапис)")
            continue
        try:
            print(f"{f.name} -> {dst}  (баланс на бялото: {convert(f, dst)})")
        except (OSError, ValueError) as e:
            bad += 1
            print(f"{f.name}: ГРЕШКА: {e}", file=sys.stderr)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
