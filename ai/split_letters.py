"""split_letters.py — режет длинную полосу текста (file_N_line.png) на
отдельные картинки букв.

Разделение по вертикальному профилю проекции (тот же принцип, что в
pipeline_1.py): пауза между чернильными столбцами больше merge_gap начинает
новую букву. Пробелы пропускаются — возвращаются только картинки букв.
"""

from pathlib import Path

import numpy as np
from PIL import Image

# параметры, подобранные автотюнингом в pipeline_1.py
MERGE_GAP = 4
CHAR_PAD = 1


def split_letters(strip: Image.Image, merge_gap: int = MERGE_GAP,
                  char_pad: int = CHAR_PAD) -> list[Image.Image]:
    """Полоса текста -> список картинок букв (во всю высоту полосы).

    Пробелы (пустые паузы) в список не попадают; чтобы знать, где они,
    используйте split_letters_with_spaces (None на месте пробела).
    """
    return [img for img in _segments(strip, merge_gap, char_pad)
            if img is not None]


def split_letters_with_spaces(strip: Image.Image, merge_gap: int = MERGE_GAP,
                              char_pad: int = CHAR_PAD) -> list[Image.Image | None]:
    """То же, но None на месте пробела (широкой пустой паузы)."""
    return _segments(strip, merge_gap, char_pad)


def _segments(strip: Image.Image, merge_gap: int,
              char_pad: int) -> list[Image.Image | None]:
    arr = np.asarray(strip)
    ink_per_col = (arr > 0).sum(axis=0)
    cols = np.where(ink_per_col > 0)[0]
    if cols.size == 0:
        return []

    runs = []
    start = prev = cols[0]
    for c in cols[1:]:
        if c - prev - 1 > merge_gap:
            runs.append((start, prev + 1))
            start = c
        prev = c
    runs.append((start, prev + 1))

    out: list[Image.Image | None] = []
    w = arr.shape[1]
    for i, (a, b) in enumerate(runs):
        if i > 0:
            gap = runs[i][0] - runs[i - 1][1]
            if gap > merge_gap:   # любая граница букв; широкая пауза = пробел
                out.append(None)
        a, b = max(0, a - char_pad), min(w, b + char_pad)
        out.append(Image.fromarray(arr[:, a:b]))
    return out


def save_letters(strip: Image.Image, out_dir: Path,
                 prefix: str = "letter", merge_gap: int = MERGE_GAP) -> int:
    """Вырезанные буквы сохраняются как out_dir/prefix_000.png и т.д."""
    out_dir.mkdir(parents=True, exist_ok=True)
    letters = split_letters(strip, merge_gap)
    for i, img in enumerate(letters):
        img.save(out_dir / f"{prefix}_{i:03d}.png")
    return len(letters)


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    src = base / "einstein_files"
    dst = base / "einstein_files_0-4_line" / "letters"
    for n in range(5):
        strip = Image.open(src / f"file_{n}_line.png")
        count = save_letters(strip, dst / f"file_{n}")
        print(f"file_{n}_line.png -> {count} букв в {dst / f'file_{n}'}")
