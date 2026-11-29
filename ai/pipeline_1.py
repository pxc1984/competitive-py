"""pipeline_1.py — дробит длинные полосы file_N_line.png на буквы и слова.

Два режима разделения на слова:
1. Пороговый (baseline): пробел = пауза между буквами шире space_gap.
2. Словарный: буквы распознаются по шаблонам (построенным из самих полос
   с опорой на метки file_N_transcribed_line.txt), а пробелы расставляет
   динамическое программирование, максимизирующее число словарных слов
   из /usr/share/dict/words.

Параметры подбираются автоматически и сохраняются в pipeline_1_params.json.
"""

import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

FOLDER_PNG = Path(__file__).resolve().parent / "einstein_files"
FOLDER_TXT = Path(__file__).resolve().parent / "einstein_files_transcribed"
PARAMS_JSON = Path(__file__).resolve().parent / "pipeline_1_params.json"

N_FILES = 5          # file_0 .. file_4
CHAR_PAD = 1         # не влияет на подсчёт, оставляем фиксированным

# сетка подбора
MERGE_GAPS = range(0, 13)      # пауза внутри буквы (штрихи не касаются)
SPACE_GAPS = range(1, 61)      # пауза шире -> пробел, а не граница букв

# для словарного режима
MIN_SPACE_GAP = 2    # минимальная пауза-кандидат в пробелы; дальше решает словарь
LINE_W, STITCH_PAD = 580, 12  # параметры стичера из einstein_files_pipeline_0.py
JUNCTION_SPACE_PENALTY = 0.03  # на стыке строк склейка слов априори вероятнее
TPL_W, TPL_H = 12, 20  # размер нормализованного шаблона буквы

HUNSPELL_DIC = Path("/usr/share/hunspell/en_US.dic")
HUNSPELL_AFF = Path("/usr/share/hunspell/en_US.aff")
FALLBACK_WORDS = Path("/usr/share/dict/words")  # запасной, замусорен proper-noun'ами


def load_affix_rules(aff_path: Path) -> dict[str, list[tuple[str, str, re.Pattern]]]:
    """Парсит SFX/PFX-правила en_US.aff: флаг -> [(strip, add, regex условия)]."""
    rules: dict[str, list[tuple[str, str, re.Pattern]]] = {}
    for raw in aff_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = raw.split()
        if not parts or parts[0] not in ("SFX", "PFX"):
            continue
        flag = parts[1] if len(parts) > 1 else ""
        if len(parts) <= 3 or parts[2] in ("Y", "N"):   # заголовок правила
            rules.setdefault(flag, [])
            continue
        strip, add = parts[2], parts[3]
        strip = "" if strip == "0" else strip   # "0" у hunspell = ничего не отрезать
        cond = parts[4] if len(parts) > 4 else "."
        # условие hunspell матчится с концом основы: переводим в regex
        pattern = "".join(
            "." if c == "." else
            c if (c == "[" or c == "]" or c == "^" or c.isalnum() or c == "-")
            else re.escape(c)
            for c in cond
        )
        try:
            rx = re.compile(pattern + r"$")
        except re.error:
            continue
        rules.setdefault(flag, []).append((strip, add, rx))
    return rules


def load_vocab() -> set[str]:
    """Словарь: основы hunspell + все аффиксные формы (s/es/ed/ing/...).

    /usr/share/dict/words не используется: там мусор вроде 'notre' и
    'youthens', который делает словарное ограничение бессмысленным.
    """
    if HUNSPELL_DIC.exists() and HUNSPELL_AFF.exists():
        rules = load_affix_rules(HUNSPELL_AFF)
        vocab: set[str] = set()
        for raw in HUNSPELL_DIC.read_text(encoding="utf-8",
                                          errors="ignore").splitlines()[1:]:
            parts = raw.strip().split("/", 1)
            stem = parts[0].strip().lower()
            if not stem.isalpha():
                continue
            vocab.add(stem)
            if len(parts) == 1:
                continue
            for flag in parts[1].strip():
                for strip, add, rx in rules.get(flag, []):
                    if not rx.search(stem):
                        continue
                    if strip:
                        if not stem.endswith(strip):
                            continue
                        variant = stem[:-len(strip)] + add
                    else:
                        variant = stem + add
                    if variant.isalpha():
                        vocab.add(variant.lower())
        return vocab
    if FALLBACK_WORDS.exists():
        return {w for w in FALLBACK_WORDS.read_text(
            encoding="utf-8", errors="ignore").split() if w.isalpha()}
    raise RuntimeError("Не найден словарь")


# ---------------------------------------------------------------- буквы ----

def segment_runs(strip: Image.Image, merge_gap: int):
    """Чернильные столбцы полосы -> отрезки (буквы) и паузы между ними."""
    arr = np.asarray(strip)
    ink_per_col = (arr > 0).sum(axis=0)
    cols = np.where(ink_per_col > 0)[0]
    if cols.size == 0:
        return [], []
    runs = []
    start = prev = cols[0]
    for c in cols[1:]:
        if c - prev - 1 > merge_gap:
            runs.append((start, prev + 1))
            start = c
        prev = c
    runs.append((start, prev + 1))
    gaps = [runs[i][0] - runs[i - 1][1] for i in range(1, len(runs))]
    return runs, gaps


def split_chars(strip: Image.Image, merge_gap: int, space_gap: int,
                char_pad: int = CHAR_PAD) -> list[Image.Image | None]:
    """Дробит полосу на буквы (Image) и пробелы (None) по порогу ширины паузы."""
    runs, gaps = segment_runs(strip, merge_gap)
    if not runs:
        return []
    w = np.asarray(strip).shape[1]
    chars: list[Image.Image | None] = []
    for i, (a, b) in enumerate(runs):
        if i > 0 and gaps[i - 1] > space_gap:
            chars.append(None)  # пробел
        a, b = max(0, a - char_pad), min(w, b + char_pad)
        chars.append(Image.fromarray(np.asarray(strip)[:, a:b]))
    return chars


# ------------------------------------------------------- автоподбор порога --

def score(params: tuple[int, int], dataset) -> int:
    """Суммарное отклонение числа букв и пробелов от эталонных меток."""
    merge_gap, space_gap = params
    if space_gap <= merge_gap:  # пробел должен отличаться от границы букв
        return 10**9
    total = 0
    for strip, label in dataset:
        chars = split_chars(strip, merge_gap, space_gap)
        letters = sum(c is not None for c in chars)
        spaces = sum(c is None for c in chars)
        total += abs(letters - len(label.replace(" ", "")))
        total += abs(spaces - label.count(" "))
    return total


def tune(dataset) -> tuple[int, int]:
    best_params, best_score = (0, 1), 10**9
    for merge_gap in MERGE_GAPS:
        for space_gap in SPACE_GAPS:
            params = (merge_gap, space_gap)
            s = score(params, dataset)
            if s < best_score:
                best_params, best_score = params, s
    return best_params


# --------------------------------------------- шаблоны букв (мини-OCR) ------

def _norm(img_arr: np.ndarray) -> np.ndarray:
    """Обрезка по чернилам и приведение к единому размеру TPL_W x TPL_H."""
    ys, xs = np.where(img_arr > 0)
    if ys.size == 0:
        return np.zeros((TPL_H, TPL_W))
    crop = Image.fromarray(img_arr[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    crop = crop.resize((TPL_W, TPL_H), Image.LANCZOS)
    return np.asarray(crop, dtype=np.float64) / 255.0


def align_segments(runs, gaps, label: str) -> list[str | None]:
    """Сопоставляет отрезки-буквы с буквами метки (для построения шаблонов).

    Если отрезков больше (буква распалась) — склеиваем пары с минимальной паузой.
    Если меньше (буквы слились) — самым широким отрезкам достаётся вторая буква.
    Возвращает список: буква метки для каждого отрезка или None.
    """
    label_letters = [c.lower() for c in label if c.isalpha()]
    idx = list(range(len(runs)))  # группы отрезков, склеиваемые вместе

    while len(idx) > len(label_letters):
        # самая маленькая пауза между соседними группами -> склеиваем
        best = min(range(len(idx) - 1), key=lambda i: gaps[idx[i + 1] - 1])
        idx[best:best + 2] = [idx[best]]
    if len(idx) < len(label_letters):
        # лишние буквы отдаём самым широким отрезкам (там слиплись две буквы)
        widths = [runs[i][1] - runs[i][0] for i in idx]
        order = sorted(range(len(idx)), key=lambda i: -widths[i])
        extra: dict[int, int] = {}
        for k in range(len(label_letters) - len(idx)):
            extra[order[k % len(order)]] = extra.get(order[k % len(order)], 0) + 1
        out: list[str | None] = []
        li = 0
        for gi in range(len(idx)):
            n = 1 + extra.get(gi, 0)
            chars = label_letters[li:li + n]
            li += n
            out.append("".join(chars) if chars else None)
        return out

    out, li = [], 0
    for _ in idx:
        out.append(label_letters[li] if li < len(label_letters) else None)
        li += 1
    return out


def build_templates(dataset, merge_gap: int):
    """kNN-база: [(буква, нормализованный вектор)] по всем файлам."""
    examples = []
    for strip, label in dataset:
        runs, gaps = segment_runs(strip, merge_gap)
        arr = np.asarray(strip)
        alignment = align_segments(runs, gaps, label)
        for (a, b), chars in zip(runs, alignment):
            if chars is None:
                continue
            for ch in chars:  # слипшиеся буквы дают один "грязный" шаблон
                examples.append((ch, _norm(arr[:, a:b])))
    return examples


def classify(seg_arr: np.ndarray, letters: list[str], vecs: np.ndarray):
    q = _norm(seg_arr).ravel()
    dists = np.abs(vecs - q).sum(axis=1)
    i = int(dists.argmin())
    return letters[i], float(dists[i])


# ------------------------------------------------- слова по словарю ---------

def word_cost(word: str, words_set: set[str], _cache: dict = {}) -> float:
    if word in _cache:
        return _cache[word]
    w = word.lower()
    if not w:
        cost = 10.0
    elif w in words_set:
        cost = 0.0
    elif len(w) == 1:
        cost = 0.0 if w in ("a", "i") else 2.0
    else:
        cost = 1.0 + 0.05 * len(w)
        # нечёткое совпадение: одна опечатка распознавания не ломает слово
        for i in range(len(w)):                   # удаление / замена буквы
            if w[:i] + w[i + 1:] in words_set:
                cost = min(cost, 0.3)
                break
            for c in "abcdefghijklmnopqrstuvwxyz":
                if w[:i] + c + w[i + 1:] in words_set:
                    cost = min(cost, 0.3)
                    break
        else:
            for i in range(len(w) + 1):           # вставка буквы
                for c in "abcdefghijklmnopqrstuvwxyz":
                    if w[:i] + c + w[i:] in words_set:
                        cost = 0.3
                        break
    _cache[word] = cost
    return cost


def junction_centers(width: int) -> list[float]:
    """x-координаты середин падов между склеенными строками полосы."""
    n_lines = round((width + STITCH_PAD) / (LINE_W + STITCH_PAD))
    return [k * (LINE_W + STITCH_PAD) + LINE_W + STITCH_PAD / 2
            for k in range(1, n_lines)]


def split_words(strip: Image.Image, examples, words_set: set[str],
                merge_gap: int, min_space_gap: int = MIN_SPACE_GAP):
    """Словарное разделение полосы на слова.

    Буквы распознаются по шаблонам, пробелы расставляет DP: границу слова
    можно провести в любой паузе шире min_space_gap, выбирается вариант
    с максимальным числом словарных слов; пробел на стыке склеенных строк
    слегка штрафуется (там чаще склейка разрезанного слова).
    Возвращает (список слов, список индексов пауз-пробелов, буквы).
    """
    runs, gaps = segment_runs(strip, merge_gap)
    arr = np.asarray(strip)
    letters_db = [e[0] for e in examples]
    vecs = np.array([e[1].ravel() for e in examples])
    chars = [classify(arr[:, a:b], letters_db, vecs)[0] for a, b in runs]
    n = len(runs)
    if n == 0:
        return [], [], []
    jc = junction_centers(strip.width)

    def space_extra(i: int) -> float:
        mid = (runs[i][1] + runs[i + 1][0]) / 2
        return JUNCTION_SPACE_PENALTY if any(abs(mid - c) < STITCH_PAD / 2 + 0.5
                                             for c in jc) else 0.0

    INF = 1e9
    dp = [INF] * (n + 1)
    back = [-1] * (n + 1)
    dp[0] = 0.0
    for j in range(1, n + 1):
        # граница слова после сегмента j-1: пауза перед сегментом j
        # должна быть шире минимальной (или это конец полосы)
        if j < n and gaps[j - 1] < min_space_gap:
            continue
        best, best_i = INF, -1
        for i in range(j - 1, -1, -1):
            if dp[i] == INF:
                continue
            cost = dp[i] + word_cost("".join(chars[i:j]), words_set) + 0.001
            if j < n:
                cost += space_extra(j - 1)
            if cost < best:
                best, best_i = cost, i
        dp[j], back[j] = best, best_i
    # задний проход
    bounds, k = [], n
    while k > 0 and back[k] >= 0:
        bounds.append(k)
        k = back[k]
    bounds.reverse()
    words, space_idx, prev = [], [], 0
    for b in bounds:
        words.append("".join(chars[prev:b]))
        if b < n:
            space_idx.append(b - 1)  # пауза после сегмента b-1
        prev = b
    return words, space_idx, chars


def evaluate_words(found: list[str], label: str) -> tuple[int, int, int]:
    """(совпавших слов, найдено, в метке) по позиционному сравнению."""
    true_words = label.split()
    n = min(len(found), len(true_words))
    exact = sum(1 for a, b in zip(found, true_words) if a.lower() == b.lower())
    return exact, len(found), len(true_words)


# ------------------------------------------------------------------ main ----

def load_dataset() -> list[tuple[Image.Image, str]]:
    data = []
    for n in range(N_FILES):
        png = FOLDER_PNG / f"file_{n}_line.png"
        txt = FOLDER_TXT / f"file_{n}_transcribed_line.txt"
        data.append((Image.open(png), txt.read_text(encoding="utf-8").strip()))
    return data


def main() -> None:
    dataset = load_dataset()
    merge_gap, space_gap = tune(dataset)
    print(f"Пороговый режим: merge_gap={merge_gap}, space_gap={space_gap} "
          f"(ошибка подсчёта {score((merge_gap, space_gap), dataset)})")

    PARAMS_JSON.write_text(
        json.dumps({"merge_gap": merge_gap, "space_gap": space_gap,
                    "char_pad": CHAR_PAD, "min_space_gap": MIN_SPACE_GAP},
                   indent=2),
        encoding="utf-8",
    )

    print("\nСловарный режим (шаблоны + DP по словарю):")
    examples = build_templates(dataset, merge_gap)
    print(f"шаблонов букв: {len(examples)}")
    words_set = load_vocab()
    print(f"{'файл':10} {'пороговый: слов':>16} {'словарный: слов':>17} "
          f"{'точных слов':>14}")
    for i, (strip, label) in enumerate(dataset):
        # baseline: слова только по порогу ширины паузы
        chars = split_chars(strip, merge_gap, space_gap)
        baseline, buf = [], ""
        for c in chars:
            if c is None:
                if buf:
                    baseline.append(buf)
                buf = ""
            else:
                buf += "?"  # буквы не распознаём — только считаем
        if buf:
            baseline.append(buf)
        # словарный режим
        words, space_idx, _ = split_words(strip, examples, words_set, merge_gap)
        exact, nf, nt = evaluate_words(words, label)
        # точность позиций пробелов (индекс сегмента, после которого пробел)
        runs, gaps = segment_runs(strip, merge_gap)
        align = align_segments(runs, gaps, label)
        pos, cnt = set(), 0
        for ch in label:
            if ch.isalpha():
                cnt += 1
            elif ch == " ":
                pos.add(cnt)
        true_idx, seg_cnt = set(), 0
        for j, a in enumerate(align):
            if a is not None:
                seg_cnt += len(a)
            if seg_cnt in pos and j + 1 < len(runs):
                true_idx.add(j)
        matched = len(set(space_idx) & true_idx)
        print(f"file_{i:<5} {len(baseline):>10} / {nt:<4} "
              f"{nf:>9} / {nt:<4} {exact:>6} ({100 * exact / nt:.0f}%)  "
              f"пробелы: {matched}/{len(true_idx)}")


if __name__ == "__main__":
    main()
