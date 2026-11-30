import spacy


class NLPProcessor:
    def __init__(self, model_name: str = "en_core_web_sm"):
        self.nlp = spacy.load(model_name)

    def process(self, sentence: str) -> dict:
        doc = self.nlp(sentence)

        result = {
            "original_text": sentence,
            "tokens": [],
            "entities": [],
            "dependencies": [],
        }

        for token in doc:
            if token.is_space:
                continue

            result["tokens"].append({
                "text": token.text,
                "lemma": token.lemma_,
                "pos": token.pos_,
                "tag": token.tag_,
                "is_stop": token.is_stop,
            })

        for entity in doc.ents:
            result["entities"].append({
                "text": entity.text,
                "label": entity.label_,
            })

        for token in doc:
            if token.is_space:
                continue

            result["dependencies"].append({
                "word": token.text,
                "dependency": token.dep_,
                "head": token.head.text,
            })

        return result


if __name__ == "__main__":
    processor = NLPProcessor()
    test_sentences = [
        "Show all customers from Mumbai",
        "Find products costing more than 5000",
        "List the top 10 employees by salary",
        "Show orders placed yesterday",
        "Calculate total revenue for each city",
    ]
    for sentence in test_sentences:
        print("\n" + "=" * 60)
        print("INPUT:", sentence)
        result = processor.process(sentence)
        print("TOKENS:", result["tokens"])
        print("ENTITIES:", result["entities"])
