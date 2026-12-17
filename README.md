# Guess Who?

Generate printable A4 photo cards for your Guess Who? game. The tool scans the photo folder and its subfolders and uses each filename, without its extension, as the printed name unless you provide a custom name.

**AI disclosure.** Most of the code and project files were created with the assistance of AI.

## Get started

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Extract the project and open a terminal in the folder containing `make_guess_who_cards.py`, `guess_who_back.py`, and `pyproject.toml`. Keep these files together.
3. Put your photos in a separate folder. JPEG, PNG, and WebP are supported.
4. Run the command below, replacing `path/to/photos` with your photo folder. On the first run, uv sets up Python 3.9 or newer and installs the dependencies as needed.

```sh
uv run make_guess_who_cards.py "path/to/photos" -o guess_who_cards.pdf
```

| Size option | Card dimensions | Cards per A4 page |
| --- | --- | --- |
| `--size 23x34` | 23 × 34 mm | Up to 42 |
| `--size 25x38` | 25 × 38 mm, the default | Up to 36 |
| `--size 28.18x42.83` | 28.18 × 42.83 mm | Up to 36 |

## Export all four versions

```sh
uv run make_guess_who_cards.py "path/to/photos" --all-variants -o cards.pdf
```

This produces `cards-23x34-blue.pdf`, `cards-23x34-red.pdf`, `cards-28.18x42.83-blue.pdf`, and `cards-28.18x42.83-red.pdf`. Each PDF includes the matching gradient backs for duplex printing. The output path supplies the filename prefix and destination folder.

All four versions share the same crops, names, and back layout. You can add `--manual-crop` to edit each photo once for the batch, and `--save-crops` to keep those edits for later runs. You can also add a logo, back text, or a saved layout. The batch selects its own sizes and colours.

## Crop and name each photo once

```sh
uv run make_guess_who_cards.py "path/to/photos" --manual-crop --save-crops -o cards.pdf
```

Drag inside the crop box to move it and drag a corner to resize it. Edit **Card name** to override the filename. Clear the field to restore the filename. Press **Enter** or choose **Use crop and name** to continue.

`--save-crops` writes `guess_who_crops.json` in the photo folder with one crop per image. All three card sizes share the same photo aspect ratio, so later runs reuse the same framing automatically. Photos without a saved crop are center-cropped. Use `--ignore-manual-crop` to center-crop all photos for a run while still using saved names.

If you have a `who_am_i_crops.json` file from the earlier tool, the new tool reads it automatically when `guess_who_crops.json` is absent. If the old file has more than one crop for a photo, the 25 × 38 mm crop takes precedence when present. Older crops with a different aspect ratio are trimmed around their center to fit. The next run with `--manual-crop --save-crops` writes the new shared file.

The crop editor and back designer require Tkinter and a graphical desktop. Run `uv run python -m tkinter` to check your setup. If Tkinter is missing, install Tk support for your Python and select that interpreter with `uv run --python "path/to/python" ...`.

## Design and print the backs

```sh
uv run make_guess_who_cards.py "path/to/photos" --back blue --back-image "path/to/logo.png" --back-text "ILSB Edition" --design-back --back-layout blue-layout.json -o blue-cards.pdf
```

In the designer, select **Image** or **Text**, drag the selected layer to move it, and use the **Size** slider to resize it. You can also choose an image or edit the text in the window. Choose **Apply design** to export. The layout file references the original image, so keep that image at the saved path.

Reuse a design with `--back-layout blue-layout.json` and omit `--design-back`. Save a separate layout for the red team if needed.

| Option | What it does |
| --- | --- |
| `--back red` or `--back blue` | Adds a preset gradient that fades to white. |
| `--back-color "#1764A0"` | Selects a custom gradient using a hex value or color name. |
| `--back-image "path/to/logo.png"` | Adds fitted artwork and preserves PNG transparency. |
| `--back-text "ILSB Edition"` | Adds vertical black text at 50% opacity. |
| `--back-outline` | Draws matching back outlines for a duplex alignment test. |
| `--back-offset -2 1` | Moves all backs 2 mm left and 1 mm down, as viewed from the back. |
| `--print-margin 25` | Fits the grid inside a 25 mm border by shrinking cards proportionally where needed. |

Use either a preset gradient or a custom color. Image and text options can be combined with either gradient or used on a white back.

Print on **A4 at actual size (100%)**. For duplex output, choose **Flip on long edge**. To check alignment, print the first two pages with `--back-outline` and compare them against a light. Adjust `--back-offset X Y` if needed. Positive X moves right and positive Y moves down when viewed from the back.

Run `uv run make_guess_who_cards.py --help` for the full option list.
