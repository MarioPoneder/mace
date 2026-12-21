"""A deterministic provider for the cross-project runs: connections and conflicts."""

import json


def first_sentence(text):
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "[^", "-", ">", "|")):
            return line.split(". ")[0].rstrip(".") + "."
    return ""


class WorkspaceProvider:
    """Pairs with the same title are the same topic; the rest are unrelated.

    Conflicts: two pages whose texts name different "rate" figures conflict; the claims carry the
    dates and roles that the page texts give in lines "Date: …" and "Role: primary|summary", and a
    line "Scope: …" makes the difference scoped.
    """

    def __init__(self, correct=True):
        self.calls = []
        self.correct = correct

    async def structured(self, content, instructions, schema):
        data = json.loads(content)
        self.calls.append(schema.__name__)
        if schema.__name__ == "ConnectionJudgments":
            return {
                "judgments": [
                    {
                        "pair": p["pair"],
                        "relation": "same_topic" if p["a"]["title"] == p["b"]["title"] else "unrelated",
                        "topic": p["a"]["title"],
                        "a_quote": first_sentence(p["a"]["text"]),
                        "b_quote": first_sentence(p["b"]["text"]),
                        "reason": "Both describe the same thing.",
                    }
                    for p in data["pairs"]
                ]
            }, {"total_tokens": 10}
        if schema.__name__ == "ConflictReport":
            pages = data["pages"]
            claims = []
            for page in pages:
                fields = {}
                for line in page["text"].splitlines():
                    if ":" in line and line.split(":", 1)[0] in ("Rate", "Date", "Role", "Scope"):
                        key, value = line.split(":", 1)
                        fields[key] = value.strip()
                if "Rate" in fields:
                    claims.append((page, fields))
            conflicts = []
            for i, (a, fa) in enumerate(claims):
                for b, fb in claims[i + 1 :]:
                    if fa["Rate"] == fb["Rate"]:
                        continue
                    conflicts.append(
                        {
                            "a_page": a["key"],
                            "a_claim": f"Rate: {fa['Rate']}",
                            "a_source_date": fa.get("Date", ""),
                            "a_primary": fa.get("Role") == "primary",
                            "b_page": b["key"],
                            "b_claim": f"Rate: {fb['Rate']}",
                            "b_source_date": fb.get("Date", ""),
                            "b_primary": fb.get("Role") == "primary",
                            "scoped": bool(fa.get("Scope") or fb.get("Scope")),
                            "scope_note": fa.get("Scope") or fb.get("Scope") or "",
                            "summary": "The pages give different rates.",
                        }
                    )
            return {"conflicts": conflicts}, {"total_tokens": 20}
        if schema.__name__ == "ClaimCorrection":
            # Replaces the outdated claim with the correct one, when the page states it as quoted.
            old = data["outdated_claim"]
            if self.correct and old in data["page"]["text"]:
                return {"old_text": old, "new_text": data["correct_claim"]["text"]}, {"total_tokens": 5}
            return {"old_text": "not in the page", "new_text": "x"}, {"total_tokens": 5}
        raise AssertionError("Unexpected schema " + schema.__name__)
