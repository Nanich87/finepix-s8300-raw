# 12-bit RAW on the Fujifilm FinePix S8300

The FinePix S8300 officially saves only JPG. Its firmware can also write the untouched 12-bit sensor data. This repository contains:

- an **SD card script** that turns 12-bit RAW on at power-up, with no firmware modification and no hidden menu;
- a **converter** from the camera's headerless RAW files to DNG, for darktable and other RAW editors.

Article in Bulgarian, with sample pictures: [12-битов RAW с Fujifilm FinePix S8300](https://gnnmobile.eu/finepix-s8300-raw/)

Tested on one S8300 with firmware 1.03. The S8200, S8400 and S8500 have a similar hidden menu, but nothing here has been tested on them.

> **Use at your own risk.** The camera functions are undocumented. Do not experiment with functions or hidden menu items that write to the camera's memory (`NAND`, `Cali`, `UpdateFW`, `UpdateVectorFont` / Load Vector Font, `Setup`, `Clamp`, erase/update main code). Owners have permanently damaged their cameras that way.

## Enable RAW

1. Copy the `sdcard/Batch` folder to the root of an SD card. The card must also contain a folder such as `DCIM/100_FUJI`; the camera creates it when you take a picture.
2. Turn the camera on and wait for the script to finish.
3. Shoot normally. Each picture is saved as `DSCOnnnn.RAW` (about 32 MB).

RAW stays on until the camera is turned off. To shoot JPG, use a card without the `Batch` folder. In RAW mode the camera does not save a usable JPG. If the camera hangs, remove the batteries and delete `Batch` from the card.

The script:

```
10 FOREIGN Take12BitCCDRaw(1)
20 END
RUN
```

`BatchScripts.txt` lists the script name without its extension, and `rawon.pat` is an identical copy of `rawon.srt`. Keep the Windows (CRLF) line endings.

## Convert to DNG

Requires Python 3, NumPy and Pillow, plus PyQt5 for the graphical version. The interface is in Bulgarian.

```
sudo apt install python3-numpy python3-pil python3-pyqt5
python3 cfai2dng_gui.py            # graphical interface
python3 cfai2dng.py FOLDER -o OUT  # command line
```

The original files are never changed. The DNG files were checked with dcraw and darktable.

### Defective pixels

12-bit files contain the sensor's defective pixels. They differ from camera to camera, so make a map for yours from two or more pictures of **different** scenes:

```
python3 make_badpixels.py DSCO0001.RAW DSCO0002.RAW
```

The converter then repairs them automatically.

## File formats

| | `DSCOnnnn.RAW` | `CFAInnnn.RAW` |
|---|---|---|
| Source | `Take12BitCCDRaw` | SAVE options in the hidden DEBUG menu |
| Size in bytes | 32,182,272 | 16,116,040 |
| Header | none | 103,240 bytes |
| Samples | 12 bits in 16-bit little-endian | 8 bits, tone curve applied |
| Dimensions | 4608 × 3492, first 17 rows are black | 4608 × 3475 |
| Bayer pattern | RGGB from row 18 (counting from 0) | GBRG |
| Black / white | 128 / 4094 | 0 / 255 |

## Limitations

- The colour matrix is approximate, fitted to a single camera JPG.
- 12-bit files get a fixed daylight white balance; adjust it in your editor.
- ISO, shutter speed and aperture are not stored in the RAW file.
- Lens distortion, chromatic aberration and noise are not corrected.
- For exposures of about 2 seconds or longer the camera is reported to save a separate dark frame, `DSCBnnnn.RAW`. It is not used yet.

## Credits

The hidden menu, the script format and the list of firmware functions come from the [CHDK forum thread on the FinePix S series](https://chdk.setepontos.com/d/6484-fujifilm-finepix-s-series), in particular the posts by altwho, lionking, DragonLord, apass, a1ex and Crutiatix.

## License

[MIT](LICENSE)
