"""einstein_files_recognizer.py — распознавание полос file_N_line.png в текст.

Пайплайн (все этапы из pipeline_1.py):
1. Шаблоны букв: строим из размеченных файлов 0-14 (нормализация + метки).
2. Буквы: вертикальная проекция режет полосу на сегменты, kNN по шаблонам
   даёт символ каждому сегменту (батчами, для скорости).
3. Слова: динамическое программирование расставляет пробелы так, чтобы
   максимизировать число слов из словаря hunspell en_US (word_cost):
   точное слово = 0, расстояние Левенштейна 1 = 0.3, иначе штраф.

Результат: einstein_files_recognized/file_N_recognized.txt для всех 46
файлов + метрики CER/WER по размеченным 0-14 (те же формулы, что в кейсе).
"""

from pathlib import Path

import numpy as np
from PIL import Image

import pipeline_1 as p1

BASE = Path(__file__).resolve().parent
FOLDER_PNG = BASE / "einstein_files"
FOLDER_TXT = BASE / "einstein_files_transcribed"
OUT = BASE / "einstein_files_recognized"
N_LABELED = 15          # file_0 .. file_14 размечены руками
N_ALL = 46
MERGE_GAP = 4           # автотюнинг из pipeline_1.py
CHUNK = 32              # размер батча kNN
MAX_WORD_LEN = 14       # длиннее слов в английском нет — ограничивает перебор DP


def load_labeled() -> list[tuple[Image.Image, str]]:
    data = []
    for n in range(N_LABELED):
        png = FOLDER_PNG / f"file_{n}_line.png"
        txt = FOLDER_TXT / f"file_{n}_transcribed_line.txt"
        data.append((Image.open(png), txt.read_text(encoding="utf-8").strip()))
    return data


def classify_batch(strip_arr: np.ndarray, runs, letters: list[str],
                   vecs: np.ndarray) -> list[str]:
    """kNN по всем сегментам полосы батчами (L1-дистанция)."""
    if not runs:
        return []
    q = np.stack([p1._norm(strip_arr[:, a:b]).ravel() for a, b in runs])
    preds = []
    for start in range(0, len(q), CHUNK):
        block = q[start:start + CHUNK]
        dists = np.abs(block[:, None, :] - vecs[None, :, :]).sum(axis=2)
        preds.extend(letters[i] for i in dists.argmin(axis=1))
    return preds


def recognize_strip(strip: Image.Image, letters_db: list[str], vecs: np.ndarray,
                    vocab: set[str], merge_gap: int = MERGE_GAP) -> str:
    """Полоса -> текст: буквы по kNN, пробелы по максимуму словарных слов (DP)."""
    runs, gaps = p1.segment_runs(strip, merge_gap)
    arr = np.asarray(strip)
    chars = classify_batch(arr, runs, letters_db, vecs)
    n = len(runs)
    if n == 0:
        return ""
    jc = p1.junction_centers(strip.width)

    def space_extra(i: int) -> float:
        mid = (runs[i][1] + runs[i + 1][0]) / 2
        return p1.JUNCTION_SPACE_PENALTY if any(abs(mid - c) < p1.STITCH_PAD / 2 + 0.5
                                                for c in jc) else 0.0

    INF = 1e9
    dp = [INF] * (n + 1)
    back = [-1] * (n + 1)
    dp[0] = 0.0
    for j in range(1, n + 1):
        if j < n and gaps[j - 1] < p1.MIN_SPACE_GAP:
            continue
        best, best_i = INF, -1
        for length in range(1, min(MAX_WORD_LEN, j) + 1):
            i = j - length
            if dp[i] == INF:
                continue
            cost = dp[i] + p1.word_cost("".join(chars[i:j]), vocab) + 0.001
            if j < n:
                cost += space_extra(j - 1)
            if cost < best:
                best, best_i = cost, i
        dp[j], back[j] = best, best_i

    words, k = [], n
    while k > 0 and back[k] >= 0:
        words.append("".join(chars[back[k]:k]))
        k = back[k]
    return " ".join(reversed(words))


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(pred: str, truth: str) -> float:
    return levenshtein(pred, truth) / max(1, len(truth))


def wer(pred: str, truth: str) -> float:
    pw, tw = pred.split(), truth.split()
    if not tw:
        return 0.0 if not pw else 1.0
    errors = sum(1 for a, b in zip(pw, tw) if a != b) + abs(len(pw) - len(tw))
    return errors / len(tw)


def main() -> None:
    labeled = load_labeled()
    examples = p1.build_templates(labeled, MERGE_GAP)
    letters_db = [e[0] for e in examples]
    vecs = np.array([e[1].ravel() for e in examples], dtype=np.float32)
    vocab = p1.load_vocab()
    print(f"шаблонов букв: {len(examples)}, слов в словаре: {len(vocab)}\n")

    OUT.mkdir(exist_ok=True)
    texts = {}
    for n in range(N_ALL):
        strip = Image.open(FOLDER_PNG / f"file_{n}_line.png")
        texts[n] = recognize_strip(strip, letters_db, vecs, vocab)
        (OUT / f"file_{n}_recognized.txt").write_text(texts[n] + "\n", encoding="utf-8")
        print(f"file_{n}: распознано", flush=True)

    print(f"{'файл':8} {'WER':>6} {'CER':>6} {'точных слов':>12}")
    tot_w = tot_c = tot_exact = tot_words = 0
    for n in range(N_LABELED):
        truth = labeled[n][1]
        pred = texts[n]
        w, c = wer(pred, truth), cer(pred, truth)
        tw, pw = truth.split(), pred.split()
        exact = sum(1 for a, b in zip(pw, tw) if a.lower() == b.lower())
        tot_w += w * len(tw)
        tot_c += c * len(truth)
        tot_exact += exact
        tot_words += len(tw)
        print(f"file_{n:<3} {w:>6.2f} {c:>6.2f} {exact:>6}/{len(tw)}")
    total_len = max(1, sum(len(labeled[n][1]) for n in range(N_LABELED)))
    print(f"\nмакро: WER={tot_w / tot_words:.2f}  CER={tot_c / total_len:.2f}  "
          f"точных слов: {tot_exact}/{tot_words} "
          f"({100 * tot_exact / max(1, tot_words):.0f}%)")

    sample = 15  # файл без метки — для наглядности
    print(f"\nпример file_{sample} (без метки):\n{texts[sample]}")


if __name__ == "__main__":
    main()
