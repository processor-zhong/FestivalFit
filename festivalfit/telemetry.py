"""Aggregate observed ADK usage only; never estimate missing tokens or costs."""


class ModelUsage:
    def __init__(self):
        self.responses = []
        self.seen = set()

    def observe(self, event):
        identifier = getattr(event, "id", None)
        if identifier is not None and identifier in self.seen:
            return
        if identifier is not None:
            self.seen.add(identifier)
        usage = getattr(event, "usage_metadata", None)
        content = getattr(event, "content", None)
        if usage is not None or getattr(content, "role", None) == "model":
            self.responses.append(usage)

    def summary(self):
        fields = {"input_tokens": "prompt_token_count", "output_tokens": "candidates_token_count",
                  "tokens": "total_token_count"}
        result = {"calls": len(self.responses) if self.responses else None,
                  "cost_usd": None, "cost_sgd": None}
        for name, attribute in fields.items():
            values = [getattr(response, attribute, None) for response in self.responses]
            result[name] = sum(values) if values and all(type(v) is int and v >= 0 for v in values) else None
        result["usage_complete"] = all(result[key] is not None for key in fields)
        return result
