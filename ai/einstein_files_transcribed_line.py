"""Склеивает построчные транскрипции (file_N_transcribed.txt) в одну строку
-> file_N_transcribed_line.txt (в той же папке einstein_files_transcribed).

Одна строка текста соответствует одному склеенному изображению file_N_line.png
(строчки на нём склеены бок о бок) — так метки удобны для обучения.

Словосплит на границах строк чинится по словарю: если последнее слово строки
и первое слово следующей образуют словарное слово (rab + ble -> rabble),
они склеиваются без пробела; если оба фрагмента не словарные (wirk + liche),
они тоже склеиваются; иначе между строками ставится пробел.
"""

from pathlib import Path
import re

FOLDER = Path(__file__).resolve().parent / "einstein_files_transcribed"

DICT_PATHS = [
    Path("/usr/share/dict/words"),
    Path("/usr/share/hunspell/en_US.dic"),
]


def load_words() -> set[str]:
    for path in DICT_PATHS:
        if not path.exists():
            continue
        words = set()
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            # hunspell: "word/FLAGS", пропускаем морфологические префиксы/суффиксы
            word = raw.split("/", 1)[0].strip().lower()
            if word.isalpha():
                words.add(word)
        if words:
            return words
    raise RuntimeError("Не найден словарь: " + ", ".join(map(str, DICT_PATHS)))


WORDS = load_words()
WORD_RE = re.compile(r"[A-Za-z]+")
END_PUNCT = re.compile(r"[.,!?;:]\s*$")

# реальные английские слова длиной <= 2; всё остальное такое короткое
# (в словаре много мусора вроде "lu") считаем осколком разрезанного слова
COMMON_SHORT = {
    "a", "i", "am", "an", "as", "at", "be", "by", "do", "go", "he",
    "if", "in", "is", "it", "me", "my", "no", "of", "on", "or",
    "so", "to", "up", "us", "we",
}


def is_word(token: str) -> bool:
    t = token.lower()
    if len(t) <= 2:
        return t in COMMON_SHORT
    return t in WORDS


def should_merge(left_tail: str, right_head: str) -> bool:
    """Склеивать ли конец предыдущего накопленного текста с началом следующей строки."""
    tail = WORD_RE.findall(left_tail)
    head = WORD_RE.findall(right_head)
    if not tail or not head:
        return False
    w1, w2 = tail[-1].lower(), head[0].lower()

    # строка кончается знаком препинания -> граница предложения, не склеиваем
    if END_PUNCT.search(left_tail.rstrip()):
        return False
    # пустые/однобуквенные "слова" не склеиваем через словарь
    joined = w1 + w2
    if joined in WORDS:
        return True
    # оба фрагмента не словарные -> вероятно одно разрезанное слово
    if not is_word(w1) and not is_word(w2):
        return True
    return False


def join_lines(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    result = lines[0]
    for line in lines[1:]:
        if should_merge(result, line):
            result += line
        else:
            result += " " + line
    return result


def main() -> None:
    files = sorted(FOLDER.glob("*_transcribed.txt"))
    files = [f for f in files if "_line" not in f.stem]
    if not files:
        print(f"В {FOLDER} нет *_transcribed.txt")
        return
    for path in files:
        joined = join_lines(path.read_text(encoding="utf-8"))
        out = path.with_name(f"{path.stem}_line.txt")
        out.write_text(joined + "\n", encoding="utf-8")
        print(f"{path.name} -> {out.name}: {len(joined)} символов")
    print(f"Готово: обработано {len(files)} файлов в {FOLDER}")


if __name__ == "__main__":
    main()
