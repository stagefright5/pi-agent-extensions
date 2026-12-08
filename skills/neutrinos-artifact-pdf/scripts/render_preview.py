#!/usr/bin/env python3
"""Render PDF pages into PNG previews or 2x2 contact sheets for fast visual review.

    python3 render_preview.py report.pdf preview/
    python3 render_preview.py report.pdf preview/ --pages 1,2,10-12
    python3 render_preview.py report.pdf preview/ --grid 2x2 --dpi 95

By default (--grid auto), renders individual full-resolution pages when inspecting
4 or fewer pages, and stitches 2x2 contact sheets when inspecting more than 4 pages
so multi-page reports take a fraction of the image reads and context tokens.
"""
import argparse
import glob
import math
import os
import re
import subprocess
import sys


def get_page_count(pdf_path):
    out = subprocess.run(['pdfinfo', pdf_path], capture_output=True, text=True, check=True).stdout
    m = re.search(r'^Pages:\s+(\d+)', out, re.MULTILINE)
    if not m:
        raise RuntimeError(f'Could not determine page count from pdfinfo output for {pdf_path}')
    return int(m.group(1))


def parse_pages(spec, total_pages):
    if not spec:
        return list(range(1, total_pages + 1))
    pages = set()
    for part in spec.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            lo_s, hi_s = part.split('-', 1)
            lo = max(1, int(lo_s))
            hi = min(total_pages, int(hi_s))
            pages.update(range(lo, hi + 1))
        else:
            p = int(part)
            if 1 <= p <= total_pages:
                pages.add(p)
    result = sorted(pages)
    if not result:
        raise ValueError(f'No valid pages in range 1..{total_pages} for --pages {spec!r}')
    return result


def contiguous_ranges(nums):
    ranges = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append((start, prev))
            start = prev = n
    ranges.append((start, prev))
    return ranges


def load_font(ImageFont, size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def stitch_contact_sheets(page_files, out_dir, cols, rows):
    from PIL import Image, ImageDraw, ImageFont

    per_sheet = cols * rows
    pad = 16
    label_h = 26
    border = 2
    font = load_font(ImageFont, 16)
    sheet_outputs = []

    for idx in range(0, len(page_files), per_sheet):
        chunk = page_files[idx:idx + per_sheet]
        imgs = [(pnum, Image.open(path).convert('RGB')) for pnum, path in chunk]
        tile_w = max(im.width for _, im in imgs)
        tile_h = max(im.height for _, im in imgs)
        actual_rows = math.ceil(len(imgs) / cols)
        actual_cols = min(cols, len(imgs))

        canvas_w = pad + actual_cols * (tile_w + 2 * border + pad)
        canvas_h = pad + actual_rows * (tile_h + label_h + 2 * border + pad)
        canvas = Image.new('RGB', (canvas_w, canvas_h), (226, 232, 240))
        draw = ImageDraw.Draw(canvas)

        for slot, (pnum, im) in enumerate(imgs):
            r, c = divmod(slot, cols)
            x0 = pad + c * (tile_w + 2 * border + pad)
            y0 = pad + r * (tile_h + label_h + 2 * border + pad)

            # Header bar with page number
            draw.rectangle([x0, y0, x0 + tile_w + 2 * border - 1, y0 + label_h - 1], fill=(0, 5, 61))
            draw.text((x0 + 10, y0 + 4), f'Page {pnum}', fill=(255, 255, 255), font=font)

            # Page border + image
            box_y = y0 + label_h
            draw.rectangle(
                [x0, box_y, x0 + tile_w + 2 * border - 1, box_y + tile_h + 2 * border - 1],
                fill=(255, 255, 255),
                outline=(148, 163, 184),
                width=border,
            )
            canvas.paste(im, (x0 + border, box_y + border))
            im.close()

        sheet_num = (idx // per_sheet) + 1
        out_path = os.path.join(out_dir, f'sheet-{sheet_num:02d}.png')
        canvas.save(out_path, compress_level=1)
        canvas.close()
        p_nums = [p for p, _ in chunk]
        label = f'page {p_nums[0]}' if len(p_nums) == 1 else f'pages {p_nums[0]}-{p_nums[-1]}'
        sheet_outputs.append((out_path, label))

    for _, path in page_files:
        if os.path.exists(path):
            os.remove(path)

    return sheet_outputs


def main():
    parser = argparse.ArgumentParser(description='Render PDF pages to PNGs or contact sheets.')
    parser.add_argument('pdf', help='Path to the PDF file')
    parser.add_argument('out_dir', help='Directory for preview PNG files')
    parser.add_argument('--pages', help='Optional page selection, e.g. 1,2,10-12')
    parser.add_argument('--grid', default='auto', help='Grid layout: auto (default), 1x1, 2x2, 3x2, etc.')
    parser.add_argument('--dpi', type=int, default=95, help='Rasterization DPI (default: 95)')
    args = parser.parse_args()

    total_pages = get_page_count(args.pdf)
    selected = parse_pages(args.pages, total_pages)
    os.makedirs(args.out_dir, exist_ok=True)

    # Remove stale preview files from previous runs
    for pattern in ('page-*.png', 'sheet-*.png'):
        for old in glob.glob(os.path.join(args.out_dir, pattern)):
            os.remove(old)

    prefix = os.path.join(args.out_dir, 'page')
    for lo, hi in contiguous_ranges(selected):
        subprocess.run(
            ['pdftoppm', '-png', '-r', str(args.dpi), '-f', str(lo), '-l', str(hi), args.pdf, prefix],
            check=True,
        )

    # Collect rendered page files in page-number order
    page_files = []
    for path in glob.glob(os.path.join(args.out_dir, 'page-*.png')):
        m = re.search(r'page-(\d+)\.png$', os.path.basename(path))
        if m:
            page_files.append((int(m.group(1)), path))
    page_files.sort()

    if args.grid == 'auto':
        cols, rows = (2, 2) if len(page_files) > 4 else (1, 1)
    else:
        m = re.fullmatch(r'(\d+)x(\d+)', args.grid.lower())
        if not m:
            sys.exit(f'Invalid --grid value {args.grid!r}; expected auto or CxR like 2x2 or 1x1')
        cols, rows = int(m.group(1)), int(m.group(2))

    outputs = None
    if cols * rows > 1 and len(page_files) > 1:
        try:
            outputs = stitch_contact_sheets(page_files, args.out_dir, cols, rows)
        except ImportError:
            print('Note: Pillow (PIL) not installed; keeping individual page PNGs.', file=sys.stderr)

    if outputs is None:
        outputs = [(path, f'page {pnum}') for pnum, path in page_files]

    print(f'PDF pages: {total_pages} (rendered {len(selected)} pages -> {len(outputs)} preview image(s))')
    for path, label in outputs:
        print(f'  {path} ({label})')


if __name__ == '__main__':
    main()
