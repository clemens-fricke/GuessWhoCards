"""Card-back geometry, layout files, and the optional desktop designer."""

import json
from pathlib import Path

from PIL import Image, ImageOps
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics


def element_bounds(width, height, image_size, text, font, gradient, layout):
    """Return left, top, width, and height in points for each visible layer."""
    sizes = {}
    if image_size:
        inset = 2 * mm if gradient else 0
        iw, ih = image_size
        scale = min((width - 2 * inset) / iw, (height - 2 * inset) / ih)
        sizes["image"] = iw * scale, ih * scale
    if text:
        ascent, descent = pdfmetrics.getAscentDescent(font, 1)
        advance = max(pdfmetrics.stringWidth(text, font, 1), 0.01)
        size = min((height - 2 * mm) / advance, (width - 2 * mm) / (ascent - descent))
        sizes["text"] = (ascent - descent) * size, advance * size

    bounds = {}
    for layer, (w, h) in sizes.items():
        cx, cy, zoom = layout.get(layer, (0.5, 0.5, 1))
        w, h = w * zoom, h * zoom
        left = min(max(cx * width - w / 2, 0), width - w)
        top = min(max(cy * height - h / 2, 0), height - h)
        bounds[layer] = left, top, w, h
    return bounds


def read_layout(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a layout object")
    for key in ("image", "text", "color"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError(f"{path}: {key} must be a string")
    layout = data.get("layout", {})
    if not isinstance(layout, dict):
        raise ValueError(f"{path}: invalid layer positions")
    for layer, position in layout.items():
        if (
            layer not in ("image", "text")
            or not isinstance(position, list)
            or len(position) != 3
            or not all(type(value) in (float, int) and 0 <= value <= 1 for value in position)
            or position[2] < 0.05
        ):
            raise ValueError(f"{path}: invalid position for {layer}")
    return data


def open_image(path):
    with Image.open(path) as image:
        return ImageOps.exif_transpose(image).convert("RGBA")


def design_back(width, height, image_path, text, gradient, layout, font, font_path):
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
        from PIL import ImageDraw, ImageFont, ImageTk
    except ImportError as error:
        raise ValueError("The back designer requires Python with Tkinter.") from error

    artwork = open_image(image_path) if image_path else None
    try:
        window = tk.Tk()
    except tk.TclError as error:
        raise ValueError("The back designer requires a graphical desktop session.") from error
    window.title("Guess Who? Card Back Designer")
    scale = min(5, max(1, (window.winfo_screenheight() - 230) / height))
    padding = 10
    size = round(width * scale), round(height * scale)
    base = Image.new("RGBA", size, "white")
    if gradient is not None:
        ramp = Image.new("RGBA", (1, size[1]))
        rgb = gradient.red, gradient.green, gradient.blue
        ramp.putdata([
            tuple(round(255 * (channel + (1 - channel) * row / (size[1] - 1))) for channel in rgb) + (255,)
            for row in range(size[1])
        ])
        base = ramp.resize(size)
    layers = dict(layout)
    selected = tk.StringVar(window, "image" if artwork else "text")
    label = tk.StringVar(window, text or "")
    zoom = tk.IntVar(window, 100)
    result = None
    preview_image = None
    drag = None

    controls = tk.Frame(window)
    controls.pack(fill="x", padx=12, pady=8)
    tk.Label(controls, text="Back text").pack(side="left")
    tk.Entry(controls, textvariable=label).pack(side="left", fill="x", expand=True, padx=8)
    toolbar = tk.Frame(window)
    toolbar.pack(fill="x", padx=12)
    tk.Label(window, text="Select a layer, drag it to move, and use Size to resize it.").pack(padx=10)
    surface = tk.Canvas(window, width=size[0] + 2 * padding, height=size[1] + 2 * padding,
                        bg="#dee3eb", highlightthickness=0)
    surface.pack(padx=12, pady=8)

    def geometry():
        return element_bounds(width, height, artwork.size if artwork else None,
                              label.get().strip(), font, gradient, layers)

    def redraw(*_):
        nonlocal preview_image
        frame = base.copy()
        bounds = geometry()
        if artwork is not None:
            x, y, w, h = (round(value * scale) for value in bounds["image"])
            frame.alpha_composite(artwork.resize((max(1, w), max(1, h)), Image.Resampling.LANCZOS), (x, y))
        if "text" in bounds:
            x, y, w, h = (round(value * scale) for value in bounds["text"])
            ascent, descent = pdfmetrics.getAscentDescent(font, 1)
            face = ImageFont.truetype(str(font_path), max(1, round(w / (ascent - descent))))
            line = Image.new("RGBA", (max(1, h), max(1, w)))
            ImageDraw.Draw(line).text(
                (line.width / 2, line.height / 2 + (ascent + descent) * face.size / 2),
                label.get().strip(), font=face, anchor="ms", fill=(0, 0, 0, 128),
            )
            frame.alpha_composite(line.transpose(Image.Transpose.ROTATE_90), (x, y))
        preview_image = ImageTk.PhotoImage(frame, master=window)
        surface.delete("all")
        surface.create_image(padding, padding, anchor="nw", image=preview_image)
        if selected.get() in bounds:
            x, y, w, h = (value * scale for value in bounds[selected.get()])
            surface.create_rectangle(x + padding, y + padding, x + w + padding, y + h + padding,
                                     outline="#2256bd", width=2)

    def select():
        zoom.set(round(layers.get(selected.get(), (0.5, 0.5, 1))[2] * 100))
        redraw()

    def resize(value):
        layer = selected.get()
        cx, cy, _ = layers.get(layer, (0.5, 0.5, 1))
        layers[layer] = cx, cy, float(value) / 100
        redraw()

    def start(event):
        nonlocal drag
        drag = None
        box = geometry().get(selected.get())
        if box:
            x, y = (event.x - padding) / scale, (event.y - padding) / scale
            left, top, w, h = box
            if left <= x <= left + w and top <= y <= top + h:
                drag = event.x, event.y, (left + w / 2) / width, (top + h / 2) / height

    def move(event):
        if drag:
            x, y, cx, cy = drag
            cx = min(max(cx + (event.x - x) / (scale * width), 0), 1)
            cy = min(max(cy + (event.y - y) / (scale * height), 0), 1)
            layers[selected.get()] = cx, cy, zoom.get() / 100
            redraw()

    def choose_image():
        nonlocal artwork, image_path
        filename = filedialog.askopenfilename(parent=window)
        if filename:
            try:
                artwork = open_image(Path(filename))
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not open image", str(error), parent=window)
                return
            image_path = Path(filename)
            layers.pop("image", None)
            selected.set("image")
            select()

    def reset():
        layers.pop(selected.get(), None)
        select()

    def apply():
        nonlocal result
        result = image_path, label.get().strip(), layers
        window.quit()

    tk.Button(controls, text="Choose image…", command=choose_image).pack(side="right")
    for layer in ("image", "text"):
        tk.Radiobutton(toolbar, text=layer.title(), variable=selected, value=layer,
                       command=select).pack(side="left")
    tk.Button(toolbar, text="Reset layer", command=reset).pack(side="right")
    tk.Scale(window, label="Size (%)", from_=5, to=100, orient="horizontal",
             variable=zoom, command=resize).pack(fill="x", padx=12)
    buttons = tk.Frame(window)
    buttons.pack(pady=8)
    tk.Button(buttons, text="Cancel", command=window.quit).pack(side="left", padx=4)
    tk.Button(buttons, text="Apply design", command=apply).pack(side="left", padx=4)
    window.protocol("WM_DELETE_WINDOW", window.quit)
    label.trace_add("write", redraw)
    surface.bind("<Button-1>", start)
    surface.bind("<B1-Motion>", move)
    try:
        select()
        window.mainloop()
    finally:
        window.destroy()
    if result is None:
        raise ValueError("Back design cancelled.")
    return result
