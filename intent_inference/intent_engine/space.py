"""Intent space: the set of candidate intents and the question bank.

Each intent is described by attribute values in [0, 1], where the value is
the probability that a user with that intent would truthfully answer "yes"
to the attribute's question (before answer noise). Attributes omitted from
an intent's definition default to 0.
"""

import json
from pathlib import Path

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data" / "intents.json"


class IntentSpace:
    def __init__(self, attributes, intents):
        # attributes: {attr_name: question_text}
        # intents: {intent_name: {attr_name: value in [0,1]}}
        self.attribute_names = list(attributes)
        self.questions = dict(attributes)
        self.intent_names = list(intents)

        unknown = {
            a for attrs in intents.values() for a in attrs
        } - set(self.attribute_names)
        if unknown:
            raise ValueError(f"intents reference undefined attributes: {sorted(unknown)}")

        # truth[intent][attr] = P(truthful "yes" | intent)
        self.truth = {
            name: {a: float(attrs.get(a, 0.0)) for a in self.attribute_names}
            for name, attrs in intents.items()
        }

    @classmethod
    def load(cls, path=DEFAULT_DATA):
        with open(path) as f:
            data = json.load(f)
        return cls(data["attributes"], data["intents"])

    def __len__(self):
        return len(self.intent_names)
