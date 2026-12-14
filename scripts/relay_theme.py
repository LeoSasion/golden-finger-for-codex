"""Shared native Tk styles and small scalable artwork for the approval window."""
from __future__ import annotations

from dataclasses import dataclass
import math
import tkinter as tk
from tkinter import font as tkfont, ttk

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # Optional for running from source.
    Image = ImageDraw = ImageTk = None


@dataclass(frozen=True)
class ThemePalette:
    name: str
    window: str
    surface: str
    surface_alt: str
    text: str
    muted: str
    border: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_text: str
    selection: str
    selection_text: str
    code_background: str
    success_text: str
    danger_text: str
    danger: str
    danger_hover: str
    danger_pressed: str
    shadow: str
    disabled_background: str
    disabled_text: str
    secondary_hover: str
    tint: str
    gold: str = "#FFCA50"
    gold_ink: str = "#30200A"


THEME_PALETTES = {
    "light": ThemePalette(
        name="light", window="#F3F2EE", surface="#FFFFFF", surface_alt="#F6F5F2",
        text="#202329", muted="#65676B", border="#DFDFDB",
        accent="#89500B", accent_hover="#724208", accent_pressed="#563205",
        accent_text="#FFFFFF", selection="#333537", selection_text="#FFFFFF",
        code_background="#F9F9F7", success_text="#116845", danger_text="#B52737",
        danger="#C32B3D", danger_hover="#B32034", danger_pressed="#98192B",
        shadow="#786239", disabled_background="#F1F1EE", disabled_text="#767874",
        secondary_hover="#EBEAE5", tint="#FFF3D3",
    ),
    "dark": ThemePalette(
        name="dark", window="#151619", surface="#202226", surface_alt="#2A2D32",
        text="#F6F6F4", muted="#B5B7BD", border="#383B41",
        accent="#F5C96B", accent_hover="#FFD684", accent_pressed="#E8AC43",
        accent_text="#201C13", selection="#F5CA70", selection_text="#221E16",
        code_background="#191B1F", success_text="#72D8AE", danger_text="#FF9C9C",
        danger="#C23546", danger_hover="#B12C40", danger_pressed="#A32534",
        shadow="#020306", disabled_background="#2B2D32", disabled_text="#979AA2",
        secondary_hover="#383B42", tint="#403524",
    ),
}


def compact_key_image(master, size, variant, state, fill, background, palette, focused):
    """A low-profile key with a satin brass face and an etched fingertip."""
    width, height = size
    enabled = state != "disabled"
    if Image is None:
        image = tk.PhotoImage(master=master, width=width, height=height)
        image.put(palette.text if focused and enabled else palette.border, to=(0, 0, width, height))
        image.put(fill, to=(2, 2, width - 2, height - 2))
        return image

    scale = 2
    w, h = width * scale, height * scale
    face = Image.new("RGB", (w, h), fill)
    gold = variant == "primary" and enabled
    pressed = state == "pressed"
    if enabled and not gold:
        # Keep the two side keys visually distinct from the approval surface.
        light = Image.new("RGB", (w, h), "#FFFFFF")
        face = Image.composite(face, Image.blend(face, light, .09), Image.linear_gradient("L").resize((w, h)))
    if gold:
        # A diagonal reflection over a fine, horizontal machined grain.
        ramp = Image.new("RGB", (8, 1))
        ramp.putdata([(185, 111, 18), (238, 175, 52), (255, 217, 112), (255, 233, 155),
                      (248, 195, 77), (225, 153, 39), (255, 215, 107), (209, 137, 29)])
        face = ramp.resize((w + h // 2, h), Image.Resampling.BILINEAR).transform(
            (w, h), Image.Transform.AFFINE, (1, .5, 0, 0, 1, 0))
        pen = ImageDraw.Draw(face, "RGBA")
        for y in range(0, h, 2):
            pen.line((0, y, w, y), (110, 58, 0, (y * 19 % 21) + 3))
        _engraving(pen, w, h)
        if state in ("hover", "pressed"):
            tint = "#A75A06" if pressed else "#FFF3AC"
            face = Image.blend(face, Image.new("RGB", (w, h), tint), .20)

    canvas = Image.new("RGB", (w, h), background)
    pen = ImageDraw.Draw(canvas)
    rim = "#81450E" if gold else palette.border
    edge = "#FFEBA3" if gold else fill
    if enabled and variant == "danger":
        rim = "#801A2A"
        edge = "#E76773"
    if focused and enabled:
        rim = palette.text
    pen.rounded_rectangle((0, 0, w-1, h-1), 20, rim)
    inset = 5 if focused and enabled else 2
    bottom = h - (3 if pressed else 9 if gold else 6)
    top = 6 if pressed else inset
    pen.rounded_rectangle((inset, top, w-inset-1, bottom), 18, edge)
    mask = Image.new("L", canvas.size)
    ImageDraw.Draw(mask).rounded_rectangle(
        (inset+2, top+3, w-inset-3, bottom-2), 16, 255)
    canvas.paste(face, (0, 0), mask)
    reduced = canvas.resize(size, Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(reduced, master=master)


def _engraving(pen, width, height):
    """Keep the etching in opposite corners, clear of the central countdown."""
    size = min(width * .25, height * .29)
    def etch(points):
        for dy, ink in ((2, (255, 251, 217, 154)), (0, (123, 64, 4, 102))):
            pen.line([(x, y + dy) for x, y in points], ink, width=3, joint="curve")

    # The ridges arch over the fingertip, then curl left towards the palm.
    for i in range(8):
        radius = .058 + i * .058
        ridge = []
        for step in range(85):
            t = step / 84
            angle = math.pi * (1 - t)
            x = radius * math.cos(angle)
            y = -radius * math.sin(angle)
            ridge.append((x, y))
        for step in range(1, 35):
            t = step / 34
            ridge.append((radius - .18 * t**2, t * (.57 - .0038 * (i - 2)**2)))
            ridge.insert(0, (-radius - .16 * t**2, t * (.46 - i * .032)))
        points = [(size * .63 + (x - .10*y) * size,
                   size * .71 + (y + .16*x) * size * 1.15) for x, y in ridge]
        if i in (2, 3, 6):
            gap = {2: 93, 3: 119, 6: 63}[i]
            etch(points[:gap])
            etch(points[gap+6:])
        else:
            etch(points)
    for i in range(5):
        y = height - 78 + i * 14
        x = width - 96 + (4 - i) * 10
        etch([(x, y), (width - 44, y), (width - 21, y - 23), (width, y - 23)])
        pen.ellipse((x-5, y-5, x+5, y+5), (116, 61, 3, 112), (255, 250, 196, 130), 2)


def _icon(name, p):
    """Original line icons on a 24-unit grid. The hand is also the app mark."""
    size = {"hand": 44, "tray": 64}.get(name, 20)
    scale = 8
    image = Image.new("RGBA", (24 * scale, 24 * scale))
    pen = ImageDraw.Draw(image)

    def points(*values):
        return tuple(round(v * scale) for v in values)

    def line(*values, color=p.text, width=1.7):
        pen.line(points(*values), color, round(width * scale), joint="curve")

    def box(x, y, right, bottom, radius, fill=None, edge=None, width=1.6):
        pen.rounded_rectangle(points(x, y, right, bottom), radius * scale, fill, edge,
                              round(width * scale))

    if name == "hand":
        box(0, 0, 24, 24, 6, p.gold)
        ink = p.gold_ink
        # Raised index finger with a cuff and three short click rays.
        pen.polygon(points(8.6,18, 5.6,13, 6.5,11.8, 9.3,13.4, 9.3,7, 12,7,
                           12,10.3, 17.9,11.5, 18,15, 16.5,18), fill=ink)
        for x, y in ((10.6,7), (13.1,10.7), (15.5,11.3), (17,12), (6.5,12.8)):
            pen.ellipse(points(x-1.2,y-1.25, x+1.2,y+1.2),fill=ink)
        box(8.7, 18.9, 16.4, 20.5, .7, ink)
        for x1,y1,x2,y2 in ((5,6,7,7),(6.4,3.4,8,5),(10.6,2,10.6,4.2),(13.3,5,14.9,3.4),(14.4,7,16.4,6)):
            line(x1,y1,x2,y2,color=ink,width=1.25)
    elif name == "clock":
        pen.ellipse(points(2.5,2.5,21.5,21.5),outline=p.text,width=14)
        line(12,6.6,12,12,15.8,14.2)
    elif name == "queue":
        for y in (5,12,19):
            box(2,y-1.6,5.2,y+1.6,1,p.text)
            line(8,y,22,y)
    elif name == "question":
        box(2,3,22,18,5,edge=p.text,width=1.9)
        line(6,17,6,21,11,17)
        line(5.8,18,10,18,color=p.surface,width=2)
        for x in (7,12,17):
            pen.ellipse(points(x-1.2,9,x+1.2,11.4),fill=p.text)
    elif name == "tray":
        box(1,1,23,23,11,p.surface_alt)
        box(7,5,17,15,1.4,p.surface,p.muted,.62)
        line(9,8,15,8,color=p.muted,width=.65)
        line(9,10.2,13,10.2,color=p.muted,width=.65)
        box(5,12,19,18,1.5,p.gold,p.accent,.65)
        box(10,13.6,14,14.6,.5,p.gold_ink)
        line(18,5,19.3,3.6,color=p.accent,width=.75)
        line(18.9,7,21,6.6,color=p.accent,width=.75)
    else:
        raise ValueError(name)
    icon = image.resize((size, size), Image.Resampling.LANCZOS)
    if name == "hand":
        return icon
    padded = Image.new("RGBA", (size, size + 8) if name == "tray" else (size + 5, size))
    padded.paste(icon)
    return padded


def _tile(fill, edge, radius, matte):
    """Tk tiles the middle, so keep the repeat area large on the two main panels."""
    scale = 4
    side = 2 * radius + (124 if radius >= 10 else 16)
    image = Image.new("RGB", (side * scale, side * scale), matte)
    ImageDraw.Draw(image).rounded_rectangle(
        (0, 0, image.width - 1, image.height - 1), radius * scale, fill, edge, scale
    )
    return image.resize((side, side), Image.Resampling.LANCZOS)


def _artwork(style, p):
    # Elements live for the Tcl interpreter's lifetime. Retain their images on
    # the style and reuse them across theme switches instead of creating timers.
    if Image is None:
        return {}
    if not hasattr(style, "_relay_images"):
        style._relay_images = {}
    images = style._relay_images

    def photo(key, image):
        if key in images:
            images[key].paste(image)
        else:
            images[key] = ImageTk.PhotoImage(image, master=style.master)
        return images[key]

    elements = set(style.element_names())
    for enabled in (False, True):
        track = Image.new("RGB", (144, 72), p.window)
        draw = ImageDraw.Draw(track)
        draw.rounded_rectangle((0, 0, 119, 71), 36, p.gold if enabled else p.muted)
        x = 57 if enabled else 9
        draw.ellipse((x, 9, x + 53, 62), p.gold_ink if enabled else "#FFFFFF")
        photo(("sound", enabled), track.resize((36, 18), Image.Resampling.LANCZOS))
    if "GF.Sound" not in elements:
        style.element_create("GF.Sound", "image", images["sound", False],
                             ("selected", images["sound", True]), sticky="")
        style.layout("HAR.TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nsew", "children": [
                ("GF.Sound", {"side": "left", "sticky": ""}),
                ("Checkbutton.focus", {"side": "left", "children": [
                    ("Checkbutton.label", {"sticky": "nsew"})]})]})])

    for name, fill, edge, radius in (
        ("Panel.HAR.TFrame", p.surface, p.border, 15),
        ("Inset.HAR.TFrame", p.surface_alt, p.surface_alt, 10),
        ("Answer.HAR.TFrame", p.tint, p.tint, 10),
        ("Diag.HAR.TButton", p.surface, p.border, 8),
        ("Quiet.HAR.TButton", p.surface_alt, p.surface_alt, 8),
        ("Detail.HAR.TButton", p.surface, p.surface, 8),
        ("Restart.HAR.TButton", p.surface, p.border, 8),
        ("Choose.HAR.TButton", p.surface, p.surface, 7),
        ("Options.HAR.TButton", p.tint, p.gold, 10),
        ("Primary.HAR.TButton", p.gold, p.gold, 8),
        ("Filter.HAR.TRadiobutton", p.surface_alt, p.surface_alt, 7),
    ):
        element = "GF." + name
        if name in {"Panel.HAR.TFrame", "Diag.HAR.TButton", "Primary.HAR.TButton"}:
            matte = p.window
        elif name == "Choose.HAR.TButton":
            matte = p.tint
        elif name == "Restart.HAR.TButton":
            matte = p.surface_alt
        else:
            matte = p.surface
        base = photo(element, _tile(fill, edge, radius, matte))
        states = []
        children = []
        if not name.endswith("TFrame"):
            variants = [("disabled", p.disabled_background, p.disabled_background),
                        ("pressed", p.accent_pressed, p.accent_pressed),
                        ("focus", fill, p.accent),
                        ("active", p.secondary_hover, p.border)]
            kind = "Button"
            if name.endswith("TRadiobutton"):
                kind = "Radiobutton"
                variants[2:2] = [("selected focus", p.selection, p.accent),
                                 ("selected", p.selection, p.selection)]
            for state, color, outline in variants:
                states.append((*state.split(), photo(element + state, _tile(color, outline, radius, matte))))
            children = [(kind + ".padding", {"sticky": "nsew", "children": [
                (kind + ".label", {"sticky": "nsew"})]})]
        if element not in elements:
            style.element_create(element, "image", base, *states, border=radius+1,
                                 padding=0, height=1, sticky="nsew")
            layout = {"sticky": "nsew"}
            if children:
                layout["children"] = children
            style.layout(name, [(element, layout)])
    return {name: photo(name, _icon(name, p)) for name in ("hand", "clock", "question", "tray", "queue")}


def configure_styles(style: ttk.Style, p: ThemePalette, window_background: str, touch_target: int):
    if not hasattr(style, "_relay_fonts"):
        style._relay_fonts = {}

    def font(points, weight="normal"):
        key = points, weight
        if key not in style._relay_fonts:
            style._relay_fonts[key] = tkfont.Font(root=style.master, family="Microsoft YaHei UI",
                                                  size=points, weight=weight)
        return style._relay_fonts[key]

    for name, background in (("HAR", p.window), ("Main.HAR", window_background), ("Card.HAR", p.surface),
                             ("Panel.HAR", p.surface), ("Inset.HAR", p.surface_alt),
                             ("Answer.HAR", p.tint)):
        style.configure(name + ".TFrame", background=background)
    style.configure("HAR.TLabel", background=p.window, foreground=p.text, font=font(10))
    for name, background, foreground, size, weight in (
        ("Title", p.window, p.text, 16, "bold"),
        ("Subtitle", p.window, p.muted, 9, "normal"),
        ("Meta", p.window, p.muted, 9, "normal"),
        ("Connection", p.window, p.success_text, 9, "normal"),
        ("ConnectionWaiting", p.window, p.muted, 9, "normal"),
        ("ConnectionError", p.window, p.danger_text, 9, "bold"),
        ("CardSection", p.surface, p.text, 12, "bold"),
        ("CardMeta", p.surface, p.muted, 10, "normal"),
        ("Timer", p.surface, p.text, 10, "bold"),
        ("TimerStatus", p.surface, p.muted, 9, "normal"),
        ("DecisionTitle", p.surface, p.text, 16, "bold"),
        ("CompactTitle", p.surface, p.text, 13, "bold"),
        ("CompactAnswer", p.tint, p.accent, 10, "bold"),
        ("DialogHeading", p.window, p.text, 11, "bold"),
        ("Answer", p.tint, p.accent, 11, "bold"),
        ("Risk", p.surface, p.danger_text, 10, "normal"),
        ("AnswerHint", p.surface, p.muted, 10, "normal"),
        ("DecisionState", p.surface, p.text, 10, "bold"),
        ("Guard", p.surface, p.muted, 9, "normal"),
        ("InsetTitle", p.surface_alt, p.text, 10, "bold"),
        ("InsetMeta", p.surface_alt, p.muted, 9, "normal"),
    ):
        style.configure(name + ".HAR.TLabel", background=background, foreground=foreground,
                        font=font(size, weight))
    for name in ("CompactTitle", "CompactAnswer"):
        style.layout(name + ".HAR.TLabel", [("Label.label", {"sticky": "nsew"})])
    style.configure("HAR.TSpinbox", fieldbackground=p.surface_alt, foreground=p.text,
                    arrowcolor=p.muted, bordercolor=p.border, lightcolor=p.surface_alt,
                    darkcolor=p.surface_alt, insertcolor=p.text, padding=(6, 5), font=font(10))
    style.map("HAR.TSpinbox", bordercolor=[("focus", p.accent)], arrowcolor=[("active", p.text)])
    style.configure("HAR.TCheckbutton", background=p.window, foreground=p.text,
                    font=font(10), focuscolor=p.accent, indicatorcolor=p.surface,
                    padding=(6, 9))
    style.map("HAR.TCheckbutton", background=[("active", p.window)],
              indicatorcolor=[("selected", p.gold), ("active", p.secondary_hover)])
    for name, bg, fg, bold in (
        ("Diag", p.surface, p.text, False), ("Detail", p.surface, p.accent, False),
        ("Quiet", p.surface_alt, p.text, False), ("Choose", p.surface, p.accent, True),
        ("Options", p.tint, p.accent, True),
        ("Restart", p.surface, p.text, False), ("Primary", p.gold, p.gold_ink, True)
    ):
        key = name + ".HAR.TButton"
        style.configure(key, background=bg, foreground=fg, anchor="center",
                        font=font(17 if name == "Options" else 10, "bold" if bold else "normal"), width=0,
                        padding=(10, 7), focuscolor=p.accent, relief="flat")
        style.map(key, background=[("disabled", p.disabled_background), ("pressed", p.accent_pressed),
                                   ("active", p.secondary_hover)],
                  foreground=[("disabled", p.disabled_text), ("pressed", p.accent_text),
                              ("active", p.text)])
    style.configure("Filter.HAR.TRadiobutton", background=p.surface_alt, foreground=p.muted,
                    padding=(10, 7), font=font(9), focuscolor=p.accent, anchor="center")
    style.map("Filter.HAR.TRadiobutton",
              background=[("pressed", p.accent_pressed), ("selected", p.selection),
                          ("active", p.secondary_hover)],
              foreground=[("pressed", p.accent_text), ("selected", p.selection_text), ("active", p.text)])
    style.configure("HAR.Treeview", background=p.surface, fieldbackground=p.surface, foreground=p.text,
                    bordercolor=p.surface, lightcolor=p.surface, darkcolor=p.surface,
                    borderwidth=0, relief="flat", rowheight=touch_target + 6, font=font(10))
    style.map("HAR.Treeview", bordercolor=[("focus", p.accent)], background=[("selected", p.selection)],
              foreground=[("selected", p.selection_text)])
    style.configure("HAR.Treeview.Heading", background=p.surface_alt, foreground=p.muted,
                    bordercolor=p.surface_alt, lightcolor=p.surface_alt, darkcolor=p.surface_alt,
                    relief="flat", font=font(9), padding=(5, 7))
    style.map("HAR.Treeview.Heading", background=[("active", p.surface_alt)])
    style.layout("HAR.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "nswe",
                 "children": [("Vertical.Scrollbar.thumb", {"sticky": "nswe"})]})])
    style.configure("HAR.Vertical.TScrollbar", background=p.border, troughcolor=p.surface,
                    bordercolor=p.surface, lightcolor=p.border, darkcolor=p.border,
                    arrowsize=12, width=12, gripcount=0)
    style.map("HAR.Vertical.TScrollbar", background=[("active", p.muted)])
    return _artwork(style, p)


def fit_fonts(style: ttk.Style, width: int) -> float:
    """Use native point sizes until the two-column layout runs out of space."""
    scale = min(style.master.winfo_fpixels("1p"), max(4 / 3, width / 640))
    for (points, _), font in style._relay_fonts.items():
        pixels = -round(points * scale)
        if font.cget("size") != pixels:
            font.configure(size=pixels)
    return scale
