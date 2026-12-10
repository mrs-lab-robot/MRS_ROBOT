import argparse
import json
import math
from pathlib import Path

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import distance_transform_edt


def main():
    parser = argparse.ArgumentParser(description="Generate the MRS VR SDF font subset")
    parser.add_argument("--font", required=True, type=Path)
    parser.add_argument("--font-index", type=int, default=2)
    parser.add_argument("--license", required=True, type=Path,
                        help="Source font's Debian copyright file containing SIL-1.1")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    characters = set(map(chr, range(32, 127)))
    for directory in (root / "src", root / "ui"):
        for source in sorted(directory.rglob("*")):
            if source.is_file() and source.suffix in {
                ".ts", ".tsx", ".js", ".jsx", ".json", ".uikitml", ".css",
            }:
                characters.update(character for character in source.read_text(encoding="utf-8")
                                  if ord(character) > 127 and character.isprintable())
    characters = sorted(characters)

    source_font = TTFont(args.font, fontNumber=args.font_index)
    cmap = source_font.getBestCmap()
    missing = [character for character in characters if ord(character) not in cmap]
    if missing:
        raise ValueError(f"Source font is missing characters: {''.join(missing)}")

    copyright_file = args.license.read_text(encoding="utf-8")
    license_block = next(block for block in copyright_file.split("\n\n")
                         if block.startswith("License: SIL-1.1\n "))
    license_text = "\n".join("" if line == " ." else line.removeprefix(" ")
                             for line in license_block.splitlines()[1:])
    copyright_block = next(block for block in copyright_file.split("\n\n")
                           if block.startswith("Files: *\n"))
    copyright_notice = copyright_block.split("Copyright: ", 1)[1].split("\nLicense:", 1)[0]

    size = 64
    supersampling = 4
    distance_range = 6
    padding = math.ceil(distance_range / 2) + 1
    units = source_font["head"].unitsPerEm
    metrics = source_font["OS/2"]
    ascent = round(metrics.sTypoAscender * size / units)
    descent = round(-metrics.sTypoDescender * size / units)
    line_height = ascent + descent + round(metrics.sTypoLineGap * size / units)
    font = ImageFont.truetype(str(args.font), size, index=args.font_index)
    large_font = ImageFont.truetype(str(args.font), size * supersampling, index=args.font_index)
    glyphs = []
    bitmaps = {}
    for character in characters:
        left, top, right, bottom = font.getbbox(character, anchor="ls")
        width = right - left
        height = bottom - top
        glyph = {
            "id": ord(character), "index": source_font.getGlyphID(cmap[ord(character)]),
            "char": character, "x": 0, "y": 0, "width": 0, "height": 0,
            "xoffset": 0, "yoffset": 0, "xadvance": font.getlength(character),
            "page": 0, "chnl": 7,
        }
        if width and height:
            width += 2 * padding
            height += 2 * padding
            mask = Image.new("L", (width * supersampling, height * supersampling))
            ImageDraw.Draw(mask).text(
                ((padding - left) * supersampling, (padding - top) * supersampling),
                character, font=large_font, fill=255, anchor="ls",
            )
            inside = np.asarray(mask) >= 128
            signed_distance = np.where(
                inside, distance_transform_edt(inside) - 0.5,
                0.5 - distance_transform_edt(~inside),
            ) / supersampling
            distance = Image.fromarray(signed_distance.astype(np.float32)).resize(
                (width, height), Image.Resampling.BOX,
            )
            values = np.rint(np.clip(0.5 + np.asarray(distance) / distance_range, 0, 1) * 255)
            bitmap = Image.fromarray(values.astype(np.uint8))
            bitmaps[character] = Image.merge("RGB", (bitmap, bitmap, bitmap))
            glyph.update(width=width, height=height,
                         xoffset=left - padding, yoffset=ascent + top - padding)
        glyphs.append(glyph)

    atlas_width = 1024
    cursor_x = 0
    cursor_y = 0
    row_height = 0
    for glyph in sorted(glyphs, key=lambda item: (-item["height"], item["id"])):
        if not glyph["width"]:
            continue
        if cursor_x + glyph["width"] > atlas_width:
            cursor_x = 0
            cursor_y += row_height + 1
            row_height = 0
        glyph.update(x=cursor_x, y=cursor_y)
        cursor_x += glyph["width"] + 1
        row_height = max(row_height, glyph["height"])
    atlas_height = 2 ** math.ceil(math.log2(cursor_y + row_height))
    atlas = Image.new("RGB", (atlas_width, atlas_height))
    for glyph in glyphs:
        if glyph["width"]:
            atlas.paste(bitmaps[glyph["char"]], (glyph["x"], glyph["y"]))

    info = {
        "pages": ["mrs-vr.png"],
        "chars": glyphs,
        "info": {
            "face": "MRS VR", "size": size, "bold": 0, "italic": 0,
            "charset": characters, "unicode": 1, "stretchH": 100,
            "smooth": 1, "aa": 1, "padding": [padding] * 4,
            "spacing": [1, 1], "outline": 0,
        },
        "common": {
            "lineHeight": line_height, "base": ascent, "ascent": ascent, "descent": descent,
            "scaleW": atlas_width, "scaleH": atlas_height, "pages": 1, "packed": 0,
            "alphaChnl": 4, "redChnl": 0, "greenChnl": 0, "blueChnl": 0,
        },
        "distanceField": {"fieldType": "sdf", "distanceRange": distance_range},
        "kernings": [],
        "license": {
            "id": "OFL-1.1", "source": source_font["name"].getDebugName(1),
            "copyright": [source_font["name"].getDebugName(0), copyright_notice],
            "text": license_text,
        },
    }
    source_font.close()
    output = root / "public" / "fonts"
    output.mkdir(parents=True, exist_ok=True)
    atlas.save(output / "mrs-vr.png", optimize=True)
    (output / "mrs-vr.json").write_text(
        json.dumps(info, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8",
    )
    print(f"Generated {len(glyphs)} glyphs in {atlas_width}x{atlas_height} atlas")


if __name__ == "__main__":
    main()
