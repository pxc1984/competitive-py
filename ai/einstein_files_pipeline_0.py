"""Пайплайн для папки einstein_files:
1) удалить шум -> сохранить как <имя>_clean.png рядом с оригиналом
2) разбить изображение на строчки (по горизонтальному профилю проекции)
   и склеить строчки бок о бок -> сохранить как <имя>_line.png
"""

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

FOLDER = Path(__file__).resolve().parent / "einstein_files"

# --- параметры предобработки ---
MEDIAN_SIZE = 3        # размер медианного фильтра (убирает точечный шум)
THRESHOLD = 110        # всё, что темнее -> фон (0), светлее -> чернила (255)
MIN_INK_ROWS = 3       # минимальная "толщина" строки текста в пикселях
GAP_MERGE = 2          # паузы между строками короче этого (в пикселях) склеиваются
LINE_PAD = 4           # отступ сверху/снизу при вырезании строки
STITCH_PAD = 12        # вертикальный отступ при склейке строк в одну полосу


def denoise(img: Image.Image) -> Image.Image:
    """Медианный фильтр + бинаризация: фон -> чёрный, текст -> белый."""
    gray = img.convert("L").filter(ImageFilter.MedianFilter(MEDIAN_SIZE))
    arr = np.asarray(gray)
    binary = np.where(arr > THRESHOLD, 255, 0).astype(np.uint8)
    return Image.fromarray(binary)


def split_lines(binary: Image.Image) -> list[Image.Image]:
    """Режет бинаризованное изображение на строки по горизонтальному профилю."""
    arr = np.asarray(binary)
    ink_per_row = (arr > 0).sum(axis=1)  # сколько "чернильных" пикселей в каждой строке

    # строки текста = участки, где чернил больше MIN_INK_ROWS
    is_text = ink_per_row > MIN_INK_ROWS

    # мелкие паузы внутри строк склеиваем, чтобы не дробить буквы с выносными
    runs = []
    start = None
    gap = 0
    for i, flag in enumerate(is_text):
        if flag:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap > GAP_MERGE:
                runs.append((start, i - gap + 1))
                start = None
    if start is not None:
        runs.append((start, len(is_text)))

    lines = []
    h, w = arr.shape
    for top, bottom in runs:
        top = max(0, top - LINE_PAD)
        bottom = min(h, bottom + LINE_PAD)
        if bottom - top < MIN_INK_ROWS:
            continue
        lines.append(Image.fromarray(arr[top:bottom]))
    return lines


def stitch_lines(lines: list[Image.Image]) -> Image.Image | None:
    """Склеивает строки бок о бок в одну длинную полосу."""
    if not lines:
        return None
    height = max(line.height for line in lines) + 2 * STITCH_PAD
    width = sum(line.width for line in lines) + STITCH_PAD * (len(lines) + 1)
    canvas = Image.new("L", (width, height), 0)
    x = STITCH_PAD
    for line in lines:
        y = (height - line.height) // 2
        canvas.paste(line, (x, y))
        x += line.width + STITCH_PAD
    return canvas


def process_file(path: Path) -> None:
    img = Image.open(path)

    clean = denoise(img)
    clean_path = path.with_name(f"{path.stem}_clean.png")
    clean.save(clean_path)

    lines = split_lines(clean)
    stitched = stitch_lines(lines)
    if stitched is None:
        print(f"{path.name}: строки не найдены, _line.png не сохранён")
        return
    line_path = path.with_name(f"{path.stem}_line.png")
    stitched.save(line_path)
    print(f"{path.name}: строк найдено {len(lines)}, размер _line.png {stitched.size}")


def main() -> None:
    files = sorted(FOLDER.glob("file_*.png"))
    files = [f for f in files if "_clean" not in f.stem and "_line" not in f.stem]
    if not files:
        print(f"В {FOLDER} нет исходных file_*.png")
        return
    for path in files:
        process_file(path)
    print(f"Готово: обработано {len(files)} файлов в {FOLDER}")


if __name__ == "__main__":
    main()
