from ml.retrieval.bm25_retriever import BM25Retriever
from ml.retrieval.models import Chunk


def make_chunk(doc_id, language, title, text, doc_type="faq"):
    return Chunk(
        chunk_id=f"{doc_id}:{language}:docx:s1:c1",
        doc_id=doc_id,
        language=language,
        chunk_index=1,
        title=title,
        section=None,
        page=None,
        unit_type="section",
        unit_id="s1",
        format="docx",
        source_path="x",
        doc_type=doc_type,
        category="test",
        chunking_profile="test",
        version="1.0",
        effective_date="2026-09-01",
        text=text,
        word_count=len(text.split()),
    )


# Six chunks per language: BM25 needs a corpus that is not tiny, because a word
# found in half of the documents or more gets no weight at all.
EN = [
    make_chunk("RET", "en", "Returns policy",
               "You can return headphones within 14 days of delivery in the original packaging.", "policy"),
    make_chunk("DEL", "en", "Delivery times",
               "Standard delivery takes 2 to 4 days in Casablanca and Rabat."),
    make_chunk("WAR", "en", "Warranty",
               "All smartphones have a 12 month warranty covering manufacturing defects."),
    make_chunk("PAY", "en", "Payment",
               "We accept credit cards, cash on arrival and bank transfer."),
    make_chunk("ACC", "en", "Account",
               "You can delete your account and personal data at any time."),
    make_chunk("PRO", "en", "Loyalty",
               "Loyalty points are earned on every purchase and expire after one year."),
]
FR = [
    make_chunk("RET", "fr", "Politique de retours",
               "Vous disposez de 14 jours pour retourner un casque dans son emballage d'origine.", "policy"),
    make_chunk("DEL", "fr", "Delais de livraison",
               "La livraison standard prend 2 a 4 jours a Casablanca et Rabat."),
    make_chunk("WAR", "fr", "Garantie",
               "Les smartphones beneficient d'une garantie de 12 mois contre les defauts de fabrication."),
    make_chunk("PAY", "fr", "Paiement",
               "Nous acceptons les cartes bancaires, le paiement a la reception et le virement."),
    make_chunk("ACC", "fr", "Compte",
               "Vous pouvez supprimer votre compte et vos donnees personnelles a tout moment."),
    make_chunk("PRO", "fr", "Fidelite",
               "Les points de fidelite expirent apres un an."),
]


def retriever():
    return BM25Retriever(EN + FR)


def test_english_query_finds_the_right_document():
    results = retriever().search("return headphones", top_k=3, language="en")
    assert results and results[0].chunk.doc_id == "RET"
    assert results[0].rank == 1


def test_french_query_finds_the_right_document():
    results = retriever().search("retourner un casque", top_k=3, language="fr")
    assert results and results[0].chunk.doc_id == "RET"


def test_language_filter_never_mixes_languages():
    for lang in ("en", "fr"):
        results = retriever().search("Casablanca livraison delivery", top_k=5, language=lang)
        assert results
        assert all(r.chunk.language == lang for r in results)


def test_metadata_filter():
    results = retriever().search("return headphones", top_k=5, language="en",
                                 filters={"doc_type": ["faq"]})
    assert all(r.chunk.doc_type == "faq" for r in results)


def test_no_common_word_gives_no_result():
    assert retriever().search("zzzz qqqq", language="en") == []


def test_top_k_is_respected_and_scores_decrease():
    results = retriever().search("Casablanca Rabat warranty", top_k=2, language="en")
    assert len(results) <= 2
    scores = [r.score for r in results]
    assert scores == sorted(scores, reverse=True)


def test_the_index_can_be_rebuilt_with_other_chunks():
    retriever = BM25Retriever(EN + FR)
    new_chunk = make_chunk("NEW", "en", "Zebra", "The zebra warranty covers stripes for twelve months and more.")
    retriever.rebuild(EN + FR + [new_chunk])
    assert retriever.search("zebra warranty stripes", top_k=1, language="en")[0].chunk.doc_id == "NEW"
    retriever.rebuild(EN + FR)
    assert all(r.chunk.doc_id != "NEW" for r in retriever.search("zebra warranty stripes", top_k=5, language="en"))
