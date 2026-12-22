import re


def stems(s):
    tokens = re.findall("[а-яёa-z0-9]+", s.lower().replace("ё", "е"))
    return {
        t[:5] if len(t) > 5 else t.rstrip("s") if len(t) > 3 else t
        for t in tokens
        if len(t) > 2 and t not in {"для", "the", "and", "for", "при", "with", "from", "или"}
    }


def affinity(text, topics):
    words = stems(text)
    return max((len(t & words) / len(t) for t in topics if t), default=0)
