import spacy


class NLPProcessor:

    def __init__(self,model_name = "en_core_web_sm"):


        self.nlp = spacy.load(model_name)


    def process(self,sentence):

        doc = self.nlp(sentence)


        result = {

            "original_text": sentence,
            "tokens": [],
            "entities": [],
            "dependencies": []

        }


        #1 tokenisation
        for token in doc:

            if token.is_space:
                continue




            token_info = {

                "text": token.text,
                "lemma": token.lemma_,
                "pos": token.pos_,
                "tag": token.tag_,
                "is_stop": token.is_stop

            }

            result["tokens"].append(token_info)

        #Named Entity Recogition
        for entity in doc.ents:


            entity_info = {
                "text": entity.text,
                "label": entity.label_

            }

            result["entities"].append(entity_info)

        # 3 Dependency parsing
        for token in doc:

            if token.is_space:
                continue


            Dependency_info = {
                "word": token.text,
                "dependency": token.dep_,
                "head": token.head.text
            }
            result["dependencies"].append(Dependency_info)
        return result






if __name__ == "__main__":

    processor = NLPProcessor()


    sentences = (

        "show customers in pune "
        "who ordered above 5000 "
        "show customers in mumbai "
    )

    output = processor.process(sentences)

    print("\nORIGINAL SENTENCE:")
    print(output["original_text"])

    print("\nTOKENS:")


    for token in output["tokens"]:
        print(token)

    print("\nNAMED ENTITES: ")


    for entity in output["entities"]:

        print(entity)

    print("\nDEPENDENCIES: ")

    for dependency in output["dependencies"]:
        print(dependency)



test_sentences = [
    "Show all customers from Mumbai",

    "Find products costing more than 5000",

    "List the top 10 employees by salary",

    "Show orders placed yesterday",

    "Calculate total revenue for each city"
]

processor = NLPProcessor()

for sentence in test_sentences:

    print("\n" + "=" * 60)
    print("INPUT:", sentence)

    result = processor.process(sentence)

    print("TOKENS:", result["tokens"])
    print("ENTITIES:", result["entities"])


