import hashlib
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .telemetry import measure

os.environ.update(
    HF_HUB_OFFLINE="1",
    TRANSFORMERS_OFFLINE="1",
    TOKENIZERS_PARALLELISM="false",
    HF_HUB_DISABLE_TELEMETRY="1",
)

GLINER_SHA = "c1ff4ec0bc00031c15530b8f3c33d3677f27949e6a0cb52e1247a6224b6c5395"
NLI_SHA = "bea744682029b64a91a6e712839bd43a9d153bb07b00927edfb0e9e46f036157"
ACHIEVED_THRESHOLD = 0.30
ROUTING_THRESHOLD = 0.90
QUANTITY = re.compile(r"\b\d+(?:[ \u00a0]\d{3})*(?:[,.]\d+)?\s+(?:прибор\w*|руб\w*)", re.IGNORECASE)


def check_model(directory, expected):
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json"):
        if not (directory / name).is_file():
            raise ValueError(f"Отсутствует {name}")
    with (directory / "model.safetensors").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("Неверная версия локальных весов")


def decision(probability):
    if not math.isfinite(probability) or not 0 <= probability <= 1:
        raise ValueError("Недопустимая вероятность")
    achieved = probability >= ACHIEVED_THRESHOLD
    confidence = probability if achieved else 1 - probability
    if confidence < ROUTING_THRESHOLD:
        return None
    return "achieved" if achieved else "not_confirmed"


@dataclass(frozen=True)
class Candidate:
    source: int
    context: str
    value: str


def candidates(source, text):
    for line in re.split(r"(?<=[.!?])\s+", text):
        for match in QUANTITY.finditer(line):
            yield Candidate(source, line, match[0])


class LocalResearch:
    def __init__(self, gliner=False, nli=False, root=None):
        root = root or Path(os.getenv("DEMO_WEIGHTS_DIR", "/models"))
        self.gliner = self.classifier = self.tokenizer = None
        if not (gliner or nli):
            return

        import torch

        torch.set_num_threads(2)
        if gliner:
            from gliner2 import AutoExtractor

            directory = root / "gliner"
            check_model(directory, GLINER_SHA)
            self.gliner = AutoExtractor.from_pretrained(str(directory), map_location="cpu")
        if nli:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            directory = root / "nli"
            check_model(directory, NLI_SHA)
            self.tokenizer = AutoTokenizer.from_pretrained(str(directory), local_files_only=True)
            self.classifier = (
                AutoModelForSequenceClassification.from_pretrained(
                    str(directory), local_files_only=True, use_safetensors=True
                )
                .float()
                .eval()
            )

    def entities(self, text, source=None):
        if self.gliner is None:
            return {}
        schema = self.gliner.create_schema().entities(
            {
                "company": "Name of the startup or its legal entity / название компании",
                "client": "Organization named as client / клиент",
                "contract": "Номер договора, к которому относится поставка",
            }
        )
        with measure("extract.entities", event_type="model.call", model="gliner2.5-multi-v1", source=source):
            result = self.gliner.extract(
                text, schema, threshold=0.5, max_len=4096, include_confidence=True, include_spans=True
            )
        output = {}
        for label, rows in result["entities"].items():
            for row in rows:
                value = row["text"]
                if (
                    1 < len(value) <= 120
                    and value in text
                    and value not in output.setdefault(label, [])
                ):
                    output[label].append(value)
        return output

    def classify(self, candidate):
        import torch

        hypothesis = (
            f"В этом фрагменте показатель со значением «{candidate.value}» у проекта "
            "за указанный период представлен как уже достигнутый, фактический результат."
        )
        encoded = self.tokenizer(
            candidate.context, hypothesis, truncation=False, return_tensors="pt"
        )
        if encoded["input_ids"].shape[-1] > 512:
            return None
        with measure(
            "classify.status", event_type="model.call", model="mdeberta-v3-base-finetuned", source=candidate.source
        ):
            with torch.inference_mode():
                probability = float(self.classifier(**encoded).logits.softmax(-1)[0, 0])
            return decision(probability)

    def prepare(self, documents):
        entities = {}
        labels = {}
        for source, text in documents.items():
            found = self.entities(text, source)
            if found:
                entities[source] = found
            if self.classifier is not None:
                for candidate in candidates(source, text):
                    labels[candidate] = self.classify(candidate)
        return entities, labels
