import numpy as np

from scripts import semantic_ablation as sa
from scripts import temporal_mining as tm
from tests.test_export_model import _fresh


def test_hash_encoder_run_produces_every_arm_with_new_columns(tmp_path):
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _fresh(fresh)
    res = sa.run(fresh, "hash", n_boot=20, n_perm=20)
    assert set(res["arms"]) == {"baseline", "+tone6", "+semantic", "+tone6+semantic", "tone6 only", "semantic only", "activity only"}
    base, both = res["arms"]["baseline"], res["arms"]["+tone6+semantic"]
    assert both["n_columns"] == base["n_columns"] + 6 * len(sa.TONE_WINDOWS) + len(sa.ANCHORS) * len(sa.SEM_WINDOWS)
    assert all(a["macro_roc_auc"] is not None for a in res["arms"].values())
    assert res["positives"] >= 3 and res["nearest_titles_of_positives"]
    near = next(iter(res["nearest_titles_of_positives"].values()))
    assert set(near) == set(sa.ANCHORS) and all("title" in v and -1.0 <= v["similarity"] <= 1.0 + 1e-9 for v in near.values())


def test_tone_columns_are_filled_from_official_titles_where_the_deployed_features_are_empty(tmp_path):
    import datetime as dt
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _fresh(fresh)
    cohort, events, status = tm.load_fresh(fresh)
    s = cohort[0]
    row, ev = tm.sample_row(s, events, {}, status)
    assert row["w365_sentiment_mean"] is None or np.isnan(row["w365_sentiment_mean"])  # the deployed column: news-only, so empty for MOPS
    tone = sa.tone_columns(ev, dt.datetime.fromisoformat(row["cutoff"]))
    assert tone["tone_w365_sentiment_mean"] is not None and tone["tone_w365_negative_news_ratio"] is not None


def test_embed_cache_roundtrip(tmp_path):
    cache = tmp_path / "e.npz"
    v1 = sa.embed(["更正財務報告", "資金貸與他人"], sa.HashEncoder(), cache)
    calls = []
    v2 = sa.embed(["更正財務報告", "資金貸與他人"], lambda t: calls.append(t) or np.zeros((len(t), 4)), cache)
    assert not calls and all(np.allclose(v1[k], v2[k]) for k in v1)
    assert abs(np.linalg.norm(v1["更正財務報告"]) - 1) < 1e-9
