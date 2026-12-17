#!/usr/bin/env python3
"""Turn a folder of photos into A4 Guess Who cards.

Install: python -m pip install "Pillow>=9.1" reportlab
Run:     python make_guess_who_cards.py "path/to/photos" -o cards.pdf
Add --manual-crop to adjust each photo in a desktop window.
Add --back-image artwork.png and optionally --back-color "#1764a0" for duplex printing.
Print on A4 at Actual size (100%). For backs, flip on the long edge.
Use --back-offset X_MM Y_MM to shift the backs right and down (negative values reverse direction).
"""

import argparse
import json
import math
import re
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


try:
    from PIL import Image, ImageOps
    from reportlab.lib.colors import HexColor, getAllNamedColors, black, white
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont, TTFError
    from reportlab.pdfgen import canvas
    import reportlab
    from guess_who_back import design_back, element_bounds, read_layout
except ImportError as error:
    raise SystemExit('Install dependencies: python -m pip install "Pillow>=9.1" reportlab') from error


# Card width, total height, and nameplate height, in millimetres.
# Keep the photo area at the same aspect ratio for every card size.
PHOTO_HEIGHT_PER_WIDTH = (38 - 6.64) / 25
CARD_SIZES = {
    label: (width, height, height - width * PHOTO_HEIGHT_PER_WIDTH)
    for label, width, height in (
        ("25x38", 25, 38),
        ("23x34", 23, 34),
        ("28.18x42.83", 28.18, 42.83),
    )
}
COLUMNS = 6
MARGIN = 20 * mm
PHOTO_DPI = 300
CARD_OUTLINE_WIDTH = 0.35
FONT_NAME = "CardNames"
CROP_FILENAME = "guess_who_crops.json"
LEGACY_CROP_FILENAME = "who_am_i_crops.json"
BACK_COLORS = {"red": "#ff0000", "blue": "#006ba6"}


def find_images(folder):
    """Find files with a Pillow-readable image extension, including subfolders."""
    Image.init()
    extensions = {
        extension
        for extension, image_format in Image.registered_extensions().items()
        if image_format in Image.OPEN and extension != ".pdf"
    }
    return sorted(
        (
            path for path in folder.rglob("*")
            if path.suffix.lower() in extensions and path.is_file()
        ),
        key=lambda path: (path.relative_to(folder).as_posix().casefold(), path.as_posix()),
    )


class CropEditor:
    """Reuse one desktop window to choose a fixed-ratio crop for each photo."""

    HANDLE_SIZE = 6

    def __init__(self):
        try:
            import tkinter as tk
            from PIL import ImageTk
        except ImportError as error:
            raise ValueError("Manual cropping requires Python with Tkinter installed.") from error

        try:
            self.window = tk.Tk()
        except tk.TclError as error:
            raise ValueError("Manual cropping requires a graphical desktop session.") from error

        self.image_tk = ImageTk
        self.window.title("Guess Who card crop")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.cancel)
        self.window.bind("<Escape>", self.cancel)
        self.window.bind("<Return>", self.accept)
        self.title = tk.Label(self.window)
        self.title.pack(pady=(10, 4))
        tk.Label(self.window, text="Drag inside to move. Drag a corner to resize.").pack()
        self.preview = tk.Canvas(
            self.window, width=min(850, self.window.winfo_screenwidth() - 60),
            height=min(600, self.window.winfo_screenheight() - 210),
            background="#222222", highlightthickness=0,
        )
        self.preview.pack(padx=10, pady=8)
        self.preview.bind("<Button-1>", self.start_drag)
        self.preview.bind("<B1-Motion>", self.drag)
        name_row = tk.Frame(self.window)
        name_row.pack(fill="x", padx=10, pady=(0, 8))
        tk.Label(name_row, text="Card name").pack(side="left", padx=(0, 8))
        self.name = tk.StringVar(master=self.window)
        tk.Entry(name_row, textvariable=self.name).pack(side="left", fill="x", expand=True)
        buttons = tk.Frame(self.window)
        buttons.pack(pady=(0, 10))
        tk.Button(buttons, text="Cancel", command=self.cancel).pack(side="left", padx=4)
        tk.Button(buttons, text="Reset crop", command=self.reset).pack(side="left", padx=4)
        tk.Button(buttons, text="Use crop and name", command=self.accept).pack(side="left", padx=4)

    def choose(self, photo, ratio, label, name, saved_box=None):
        self.title.configure(text=label)
        self.name.set(name)
        self.image_width, self.image_height = photo.size
        self.ratio = ratio
        preview_width = int(self.preview["width"])
        preview_height = int(self.preview["height"])
        scale = min((preview_width - 20) / photo.width, (preview_height - 20) / photo.height)
        preview_size = tuple(max(1, round(length * scale)) for length in photo.size)
        thumbnail = photo.resize(preview_size, Image.Resampling.LANCZOS)
        self.scale_x = thumbnail.width / photo.width
        self.scale_y = thumbnail.height / photo.height
        self.offset_x = (preview_width - thumbnail.width) / 2
        self.offset_y = (preview_height - thumbnail.height) / 2
        self.preview_image = self.image_tk.PhotoImage(thumbnail, master=self.window)
        self.preview.delete("all")
        self.preview.create_image(
            self.offset_x, self.offset_y, anchor="nw", image=self.preview_image,
        )
        self.drag_origin = None
        self.cancelled = False
        if saved_box is None:
            self.reset()
        else:
            self.box = saved_box
            self.redraw()
        self.window.mainloop()
        if self.cancelled:
            raise ValueError("Crop editing cancelled. No PDF was written.")
        return self.box, self.name.get().strip()

    def reset(self):
        width = min(self.image_width, self.image_height * self.ratio)
        height = width / self.ratio
        left = max(0, (self.image_width - width) / 2)
        top = max(0, (self.image_height - height) / 2)
        self.box = (
            left, top, min(self.image_width, left + width), min(self.image_height, top + height),
        )
        self.redraw()

    def preview_point(self, x, y):
        return self.offset_x + x * self.scale_x, self.offset_y + y * self.scale_y

    def redraw(self):
        self.preview.delete("crop")
        left, top, right, bottom = self.box
        x1, y1 = self.preview_point(left, top)
        x2, y2 = self.preview_point(right, bottom)
        self.preview.create_rectangle(x1, y1, x2, y2, outline="black", width=4, tags="crop")
        self.preview.create_rectangle(x1, y1, x2, y2, outline="white", width=2, tags="crop")
        for x in (x1, x2):
            for y in (y1, y2):
                size = self.HANDLE_SIZE
                self.preview.create_rectangle(
                    x - size, y - size, x + size, y + size,
                    fill="white", outline="black", tags="crop",
                )

    def start_drag(self, event):
        self.drag_origin = None
        left, top, right, bottom = self.box
        for edge_x, anchor_x in ((left, right), (right, left)):
            for edge_y, anchor_y in ((top, bottom), (bottom, top)):
                x, y = self.preview_point(edge_x, edge_y)
                if max(abs(x - event.x), abs(y - event.y)) <= self.HANDLE_SIZE:
                    self.drag_origin = event.x, event.y, self.box
                    self.resize_anchor = anchor_x, anchor_y, edge_x - anchor_x, edge_y - anchor_y
                    return
        x1, y1 = self.preview_point(left, top)
        x2, y2 = self.preview_point(right, bottom)
        if x1 <= event.x <= x2 and y1 <= event.y <= y2:
            self.drag_origin = event.x, event.y, self.box
            self.resize_anchor = None

    def drag(self, event):
        if self.drag_origin is None:
            return

        start_x, start_y, box = self.drag_origin
        dx = (event.x - start_x) / self.scale_x
        dy = (event.y - start_y) / self.scale_y
        left, top, right, bottom = box
        if self.resize_anchor is None:
            dx = min(max(dx, -left), self.image_width - right)
            dy = min(max(dy, -top), self.image_height - bottom)
            self.box = left + dx, top + dy, right + dx, bottom + dy
        else:
            x, y, vector_x, vector_y = self.resize_anchor
            # Project the drag onto the crop diagonal to preserve its aspect ratio.
            factor = 1 + (dx * vector_x + dy * vector_y) / (vector_x**2 + vector_y**2)
            limit_x = (self.image_width - x) if vector_x > 0 else x
            limit_y = (self.image_height - y) if vector_y > 0 else y
            maximum = min(limit_x / abs(vector_x), limit_y / abs(vector_y))
            minimum = min(maximum, 20 / max(
                abs(vector_x) * self.scale_x, abs(vector_y) * self.scale_y,
            ))
            factor = min(max(factor, minimum), maximum)
            x1, x2 = sorted((x, x + vector_x * factor))
            y1, y2 = sorted((y, y + vector_y * factor))
            self.box = max(0, x1), max(0, y1), min(self.image_width, x2), min(self.image_height, y2)
        self.redraw()

    def accept(self, _event=None):
        self.window.quit()

    def cancel(self, _event=None):
        self.cancelled = True
        self.window.quit()

    def close(self):
        self.window.destroy()


def load_photo(path, preserve_alpha=False):
    try:
        with Image.open(path) as source:
            photo = ImageOps.exif_transpose(source)
            rgba = photo.convert("RGBA")
            if preserve_alpha:
                return rgba
            paper = Image.new("RGB", rgba.size, "white")
            paper.paste(rgba, mask=rgba.getchannel("A"))
            return paper
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError(f"Could not read image {path}: {error}") from error


class CropSettings:
    """Store one crop box and optional custom name per image."""

    def __init__(self, folder, ignore=False, save=False):
        self.folder = folder
        self.path = folder / CROP_FILENAME
        self.save = save
        self.data = {}
        source = self.path if self.path.exists() else folder / LEGACY_CROP_FILENAME
        if source.exists():
            try:
                self.data = json.loads(source.read_text(encoding="utf-8"))
                if not isinstance(self.data, dict) or any(
                    not isinstance(entries, dict) for entries in self.data.values()
                ):
                    raise ValueError("expected crop settings as a JSON object")
            except (OSError, ValueError) as error:
                if not ignore:
                    raise ValueError(f"Could not read {source}: {error}") from error
                self.data = {}
        self.names = self.data.setdefault("names", {})
        entries = self.data.setdefault("crops", {})
        # Use the original default size first when an older file contains several crops.
        for legacy_size in CARD_SIZES:
            for path, entry in self.data.pop(legacy_size, {}).items():
                entries.setdefault(path, entry)
        self.entries = {} if ignore else entries

    def get_name(self, path):
        name = self.names.get(path.relative_to(self.folder).as_posix())
        return name if isinstance(name, str) and name.strip() else path.stem

    def get(self, path, photo, ratio):
        entry = self.entries.get(path.relative_to(self.folder).as_posix())
        if not isinstance(entry, dict) or entry.get("image_size") != list(photo.size):
            return None
        box = entry.get("box")
        if not isinstance(box, list) or len(box) != 4 or not all(
            isinstance(value, (int, float)) for value in box
        ):
            return None
        left, top, right, bottom = box
        if not (0 <= left < right <= photo.width and 0 <= top < bottom <= photo.height):
            return None

        # Trim old crops about their centre when their aspect ratio differs.
        width, height = right - left, bottom - top
        if math.isclose(width / height, ratio):
            return tuple(box)
        if width / height > ratio:
            inset = (width - height * ratio) / 2
            return left + inset, top, right - inset, bottom
        inset = (height - width / ratio) / 2
        return left, top + inset, right, bottom - inset

    def remember(self, path, photo, box, name):
        key = path.relative_to(self.folder).as_posix()
        if name == path.stem:
            self.names.pop(key, None)
        else:
            self.names[key] = name
        self.entries[key] = {
            "image_size": list(photo.size),
            "box": list(box),
        }

    def write(self):
        if not self.save:
            return
        write_json(self.path, self.data)


def write_json(path, data):
    temporary_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=".guess-who-", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(data, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def draw_card(pdf, path, x, y, card_size, editor=None, label=None, crops=None):
    width, height, plate = card_size
    photo_height = height - plate
    pixels = tuple(round(points * PHOTO_DPI / 72) for points in (width, photo_height))
    photo = load_photo(path)
    ratio = width / photo_height
    box = crops.get(path, photo, ratio) if crops is not None else None
    name = crops.get_name(path) if crops is not None else path.stem
    if editor is not None:
        box, name = editor.choose(photo, ratio, label, name, saved_box=box)
        name = name or path.stem
        if crops is not None:
            crops.remember(path, photo, box, name)
    if box is None:
        photo = ImageOps.fit(photo, pixels, method=Image.Resampling.LANCZOS)
    else:
        photo = photo.resize(pixels, Image.Resampling.LANCZOS, box=box)

    pdf.drawImage(ImageReader(photo), x, y + plate, width, photo_height)
    pdf.setLineWidth(CARD_OUTLINE_WIDTH)
    pdf.rect(x, y, width, height)

    available_width = width - 2 * mm
    width_at_one_point = pdfmetrics.stringWidth(name, FONT_NAME, 1)
    font_size = min(9, available_width / width_at_one_point) if width_at_one_point else 9
    ascent, descent = pdfmetrics.getAscentDescent(FONT_NAME, font_size)
    pdf.setFont(FONT_NAME, font_size)
    pdf.drawCentredString(x + width / 2, y + (plate - ascent - descent) / 2, name)


def parse_back_color(value):
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        return HexColor("#" + value.lstrip("#"))
    color = getAllNamedColors().get(value.lower())
    if color is None:
        raise argparse.ArgumentTypeError("use a color name or a six-digit hex color")
    return color


def draw_backs(pdf, positions, width, height, page_width, logo, gradient, offset,
               outline, text, layout):
    bounds = element_bounds(width, height, logo.getSize() if logo else None,
                            text, FONT_NAME, gradient, layout)

    # A portrait sheet flipped on its long edge reverses column positions.
    dx, dy = offset
    for front_x, front_y in positions:
        x = page_width - front_x - width + dx
        y = front_y - dy
        if gradient is not None:
            pdf.saveState()
            border = pdf.beginPath()
            border.rect(x, y, width, height)
            pdf.clipPath(border, stroke=0, fill=0)
            pdf.linearGradient(x, y + height, x, y, [gradient, white])
            pdf.restoreState()
        if logo is not None:
            left, top, w, h = bounds["image"]
            pdf.drawImage(logo, x + left, y + height - top - h, w, h, mask="auto")
        if text:
            left, top, w, h = bounds["text"]
            ascent, descent = pdfmetrics.getAscentDescent(FONT_NAME, 1)
            font_size = w / (ascent - descent)
            pdf.saveState()
            pdf.translate(x + left + w / 2, y + height - top - h / 2)
            pdf.rotate(90)
            pdf.setFillColor(black)
            pdf.setFillAlpha(0.5)
            pdf.setFont(FONT_NAME, font_size)
            pdf.drawCentredString(0, -(ascent + descent) * font_size / 2, text)
            pdf.restoreState()
        if outline:
            pdf.setLineWidth(CARD_OUTLINE_WIDTH)
            pdf.rect(x, y, width, height)


def make_pdf(paths, output, size, font_path, editor=None, back=None, back_image=None,
             crops=None, back_color=None, back_offset=(0, 0), back_outline=False,
             back_text=None, back_layout=None, print_margin=None):
    pdfmetrics.registerFont(TTFont(FONT_NAME, str(font_path)))
    width, height, plate = (value * mm for value in CARD_SIZES[size])
    page_width, page_height = A4
    rows = int((page_height - 2 * MARGIN) // height)
    per_page = COLUMNS * rows
    top_margin = MARGIN
    if print_margin is not None:
        margin = print_margin * mm
        scale = min(1, (page_width - 2 * margin) / (COLUMNS * width),
                    (page_height - 2 * margin) / (rows * height))
        width, height, plate = width * scale, height * scale, plate * scale
        top_margin = (page_height - rows * height) / 2
    left = (page_width - COLUMNS * width) / 2

    pdf = canvas.Canvas(str(output), pagesize=A4)
    pdf.setTitle("Guess Who cards")
    gradient = HexColor(BACK_COLORS[back]) if back else back_color
    logo = ImageReader(load_photo(back_image, preserve_alpha=True)) if back_image else None
    duplex = gradient is not None or logo is not None or back_outline or bool(back_text)
    offset = tuple(value * mm for value in back_offset)
    for start in range(0, len(paths), per_page):
        positions = []
        for slot, path in enumerate(paths[start:start + per_page]):
            row, column = divmod(slot, COLUMNS)
            x = left + column * width
            y = page_height - top_margin - (row + 1) * height
            positions.append((x, y))
            label = f"{start + slot + 1} of {len(paths)}  |  {path.name}"
            draw_card(pdf, path, x, y, (width, height, plate), editor, label, crops)
        pdf.showPage()
        if duplex:
            draw_backs(pdf, positions, width, height, page_width, logo, gradient, offset, back_outline,
                       back_text, back_layout or {})
            pdf.showPage()
    pdf.save()
    sheets = (len(paths) + per_page - 1) // per_page
    return sheets * (2 if duplex else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="Photo folder to scan recursively")
    parser.add_argument("-o", "--output", type=Path, default=Path("guess_who_cards.pdf"),
                        help="Output PDF path (default: guess_who_cards.pdf)")
    parser.add_argument("--size", choices=CARD_SIZES,
                        help="Card dimensions in mm (default: 25x38)")
    parser.add_argument("--font", type=Path,
                        default=Path(reportlab.__file__).parent / "fonts" / "Vera.ttf",
                        help="TrueType font with glyphs for your filenames")
    crop_mode = parser.add_mutually_exclusive_group()
    crop_mode.add_argument("--manual-crop", action="store_true",
                           help="Open a window to adjust each crop before exporting")
    crop_mode.add_argument("--ignore-manual-crop", action="store_true",
                           help="Ignore saved crops and center-crop all photos")
    parser.add_argument("--save-crops", action="store_true",
                        help=f"With --manual-crop, save crops and names to {CROP_FILENAME} in the photo folder")
    backs = parser.add_mutually_exclusive_group()
    backs.add_argument("--back", choices=BACK_COLORS,
                       help="Add a preset gradient for long-edge duplex printing")
    backs.add_argument("--back-color", type=parse_back_color, metavar="COLOR",
                       help="Set the back gradient from this color to white (name or hex)")
    parser.add_argument("--back-image", type=Path, metavar="IMAGE",
                        help="Fit this image onto every card back, preserving PNG transparency")
    parser.add_argument("--back-offset", type=float, nargs=2, metavar=("X_MM", "Y_MM"),
                        default=(0, 0),
                        help="Shift the backs in mm as viewed on the back page (positive: right, down)")
    parser.add_argument("--back-outline", action="store_true",
                        help="Draw the card outlines on the back for duplex alignment")
    parser.add_argument("--back-text", metavar="TEXT", help="Add vertical black text at half opacity")
    parser.add_argument("--design-back", action="store_true", help="Open the card-back designer")
    parser.add_argument("--back-layout", type=Path, metavar="JSON", help="Load or save a back design")
    parser.add_argument("--print-margin", type=float, metavar="MM",
                        help="Fit the grid inside this minimum A4 border")
    parser.add_argument("--all-variants", action="store_true",
                        help="Export red and blue PDFs in the smallest and largest card sizes")
    args = parser.parse_args()
    if args.all_variants and (args.size or args.back or args.back_color is not None):
        parser.error("--all-variants chooses the sizes and gradients; omit --size, --back, and --back-color")
    sizes = [args.size or "25x38"]
    if args.all_variants:
        by_area = sorted(CARD_SIZES, key=lambda size: CARD_SIZES[size][0] * CARD_SIZES[size][1])
        sizes = [by_area[-1], by_area[0]]
    if args.print_margin is not None and not 0 <= args.print_margin < 90:
        parser.error("--print-margin must be at least 0 and less than 90 mm")
    if args.back_layout and args.back_layout.suffix.lower() != ".json":
        parser.error("--back-layout requires a .json filename")
    if not all(math.isfinite(value) for value in args.back_offset):
        parser.error("--back-offset requires two finite numbers")
    if args.save_crops and not args.manual_crop:
        parser.error("--save-crops requires --manual-crop")
    if not args.folder.is_dir():
        parser.error(f"Image folder does not exist: {args.folder}")
    if args.output.suffix.lower() != ".pdf":
        parser.error("The output filename must end in .pdf")
    editor = None
    try:
        crops = CropSettings(args.folder, args.ignore_manual_crop, args.save_crops)
        layout_file = args.back_layout
        if layout_file and layout_file.resolve() == crops.path.resolve():
            raise ValueError("Choose a separate file for the back layout.")
        design = {}
        if layout_file and (layout_file.exists() or not args.design_back):
            design = read_layout(layout_file)
        layout = design.get("layout", {})
        gradient = HexColor(BACK_COLORS[args.back]) if args.back else args.back_color
        if args.all_variants:
            gradient = HexColor(BACK_COLORS["blue"])
        elif gradient is None and design.get("color"):
            gradient = parse_back_color(design["color"])
        image = args.back_image
        if not image and design.get("image"):
            image = layout_file.parent / design["image"]
        text = args.back_text if args.back_text is not None else design.get("text", "")
        text = (text or "").strip()
        if (args.back_text is not None and not text) or len(text.splitlines()) > 1:
            raise ValueError("--back-text requires one non-empty line.")
        if args.design_back:
            pdfmetrics.registerFont(TTFont(FONT_NAME, str(args.font)))
            width, height = (value * mm for value in CARD_SIZES[sizes[0]][:2])
            image, text, layout = design_back(
                width, height, image, text, gradient, layout, FONT_NAME, args.font,
            )
        if any(args.back_offset) and not (gradient or image or text or args.back_outline):
            raise ValueError("Back offsets require back content or --back-outline.")
        artwork = image.resolve() if image else None
        paths = [path for path in find_images(args.folder) if path.resolve() != artwork]
        if not paths:
            raise ValueError(f"No supported images found in {args.folder}")
        if args.manual_crop:
            editor = CropEditor()
        jobs = [(sizes[0], gradient, args.output)]
        if args.all_variants:
            jobs = [
                (size, HexColor(color), args.output.with_name(
                    f"{args.output.stem}-{size}-{name}{args.output.suffix}"
                ))
                for size in sizes
                for name, color in (("blue", BACK_COLORS["blue"]), ("red", BACK_COLORS["red"]))
            ]
        results = []
        for index, (size, color, output) in enumerate(jobs):
            pages = make_pdf(
                paths, output, size, args.font, editor=editor if index == 0 else None,
                back_image=image, crops=crops, back_color=color,
                back_offset=args.back_offset, back_outline=args.back_outline,
                back_text=text, back_layout=layout, print_margin=args.print_margin,
            )
            results.append((output, pages))
        crops.write()
        if args.design_back and layout_file:
            write_json(layout_file, {
                "image": str(image.resolve()) if image else None,
                "text": text,
                "color": gradient.hexval().replace("0x", "#") if gradient else None,
                "layout": layout,
            })
    except (OSError, ValueError, TTFError, argparse.ArgumentTypeError) as error:
        parser.exit(1, f"Error: {error}\n")
    finally:
        if editor is not None:
            editor.close()
    for output, pages in results:
        print(f"Wrote {len(paths)} cards on {pages} A4 page(s) to {output}")
    if args.save_crops:
        print(f"Saved crops and names to {crops.path}")


if __name__ == "__main__":
    main()
