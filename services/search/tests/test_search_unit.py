"""Unit tests for the query building and result shaping in app/search.py, with a fake Elasticsearch.

These check what is sent to Elasticsearch and how its answer is turned into the API response,
without needing a running cluster.
"""

import pytest

from app.search import (
    MAX_SUGGESTIONS,
    RESULT_FIELDS,
    SEARCH_FIELDS,
    SORTS,
    _money,
    build_query,
    search_products,
    suggest_products,
)


class FakeEs:
    """Records the last search call and returns a canned response."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def es_response(*, hits=(), total=None, categories=(), price_low=None, price_high=None):
    return {
        "hits": {"total": {"value": len(hits) if total is None else total}, "hits": [{"_source": h} for h in hits]},
        "aggregations": {
            "colours": {"buckets": [{"key": "Navy", "doc_count": 3}]},
            "sizes": {"buckets": [{"key": "M", "doc_count": 2}, {"key": "L", "doc_count": 1}]},
            "categories": {"buckets": list(categories)},
            "price_low": {"value": price_low},
            "price_high": {"value": price_high},
        },
    }


def search(es, **overrides):
    args = {"q": "", "category": None, "brand": None, "colour": None, "size": None,
            "min_price": None, "max_price": None, "sort": "relevance", "page": 1, "page_size": 24}
    return search_products(es, "products", **{**args, **overrides})


# --- build_query -------------------------------------------------------------------------------


def test_an_empty_search_matches_every_listed_product():
    expected = {"bool": {"must": [{"match_all": {}}], "filter": [{"term": {"listed": True}}]}}
    assert build_query("", None, None) == expected


def test_text_is_searched_across_weighted_fields_with_typo_tolerance():
    must = build_query("nike trainers", None, None)["bool"]["must"]
    assert must == [{"multi_match": {"query": "nike trainers", "fields": SEARCH_FIELDS, "fuzziness": "AUTO"}}]
    assert SEARCH_FIELDS[0] == "name^4"  # the name counts most


def test_a_price_range_matches_products_whose_own_range_overlaps_it():
    filters = build_query("", "10", "50.5")["bool"]["filter"]
    assert {"range": {"price_max": {"gte": 10.0}}} in filters
    assert {"range": {"price_min": {"lte": 50.5}}} in filters


def test_a_zero_minimum_price_is_still_applied():
    filters = build_query("", 0, None)["bool"]["filter"]
    assert {"range": {"price_max": {"gte": 0.0}}} in filters


# --- search_products ---------------------------------------------------------------------------


def test_paging_sorting_and_returned_fields():
    es = FakeEs(es_response())
    search(es, sort="price_desc", page=3, page_size=20)

    call = es.calls[0]
    assert call["index"] == "products"
    assert call["sort"] == SORTS["price_desc"]
    assert (call["from_"], call["size"]) == (40, 20)
    assert call["source_includes"] == RESULT_FIELDS
    assert call["track_total_hits"] is True


def test_every_sort_ends_with_product_id_so_pages_never_overlap():
    for name, sort in SORTS.items():
        assert sort[-1] == {"product_id": "asc"}, name


def test_without_chosen_filters_there_is_no_post_filter():
    es = FakeEs(es_response())
    search(es, q="shirt")
    assert "post_filter" not in es.calls[0]


def test_chosen_category_brand_colour_and_size_filter_after_the_facets_are_counted():
    es = FakeEs(es_response())
    search(es, category="men", brand="Nike", colour="Navy", size="M")

    filters = es.calls[0]["post_filter"]["bool"]["filter"]
    assert filters == [
        {"term": {"category_slugs": "men"}},
        {"term": {"brand.raw": {"value": "Nike", "case_insensitive": True}}},
        {"term": {"colours": "Navy"}},
        {"term": {"sizes": "M"}},
    ]
    # The main query (and so the facets) does not include them.
    assert "category_slugs" not in str(es.calls[0]["query"])


def test_the_response_is_shaped_for_the_storefront():
    hit = {"product_id": 7, "slug": "navy-tee", "name": "Navy tee"}
    es = FakeEs(es_response(
        hits=[hit], total=41,
        categories=[{"key": "t-shirts", "doc_count": 5, "name": {"buckets": [{"key": "T-shirts"}]}}],
        price_low=4.5, price_high=120.0,
    ))

    result = search(es, page=2, page_size=24)

    assert result["total"] == 41
    assert (result["page"], result["page_size"]) == (2, 24)
    assert result["results"] == [hit]
    assert result["facets"]["colours"] == [{"value": "Navy", "count": 3}]
    assert result["facets"]["sizes"] == [{"value": "M", "count": 2}, {"value": "L", "count": 1}]
    assert result["facets"]["categories"] == [{"slug": "t-shirts", "name": "T-shirts", "count": 5}]
    assert result["facets"]["price"] == {"min": "4.50", "max": "120.00"}


def test_a_category_without_a_name_falls_back_to_its_slug():
    es = FakeEs(es_response(categories=[{"key": "sale", "doc_count": 2, "name": {"buckets": []}}]))
    assert search(es)["facets"]["categories"] == [{"slug": "sale", "name": "sale", "count": 2}]


def test_no_matches_give_empty_results_and_no_price_range():
    result = search(FakeEs(es_response()))
    assert result["total"] == 0
    assert result["results"] == []
    assert result["facets"]["price"] == {"min": None, "max": None}


@pytest.mark.parametrize("value, text", [(None, None), (0, "0.00"), (19.999, "20.00"), (5, "5.00")])
def test_money_is_two_decimal_places(value, text):
    assert _money(value) == text


# --- suggest_products --------------------------------------------------------------------------


def test_suggestions_ask_for_a_fuzzy_prefix_and_return_name_id_and_slug():
    es = FakeEs({"suggest": {"products": [{"options": [
        {"text": "Navy tee", "_id": "7", "_source": {"slug": "navy-tee"}},
        {"text": "Nike", "_id": "9"},
    ]}]}})

    suggestions = suggest_products(es, "products", "na")

    completion = es.calls[0]["suggest"]["products"]
    assert completion["prefix"] == "na"
    assert completion["completion"]["size"] == MAX_SUGGESTIONS
    assert completion["completion"]["skip_duplicates"] is True
    assert es.calls[0]["size"] == 0
    assert suggestions == [
        {"text": "Navy tee", "product_id": "7", "slug": "navy-tee"},
        {"text": "Nike", "product_id": "9", "slug": None},
    ]
