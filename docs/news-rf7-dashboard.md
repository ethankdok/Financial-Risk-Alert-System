# News RF7 dashboard integration

## Scope
The independent financial-risk-forecast.html page (財報風險預警) is separate from financial-audit.html (企業健檢). The new News-only 7X Random Forest module is separate from the existing financial DT/SVM, Beneish/Dechow and Cofacts modules. No fraud/no-fraud output, no calibrated probabilities, no composite financial/news score. The supplied model is a research pilot (179 companies, 7 positive, 172 provisional negatives, 4-fold CV recall 0.28571, F1 0.33333, AP 0.27035). Do not enable public production inference until validation/approval.

## Deployment assets (not committed)
Extract FinTrust_News_7X_RandomForest.joblib from the supplied ZIP. SHA256 9dfe281de23578e9cffb63cc0613daddb13b7313381957be9336131af278faf7. Existing backend requirements pin the supplied sklearn version 1.8.0. Configure the following on the FastAPI service (server-controlled paths only):
- FINTRUST_RF7_MODEL_PATH: local absolute path or gs://bucket/object for the original model artifact.
- FINTRUST_RF7_SNAPSHOT_PATH: local absolute path or gs://bucket/object for the approved JSON snapshot.
For Cloud Run use private GCS objects and read-only service account access. The client cannot upload arbitrary pickle files or choose the model or snapshot location. Never commit licensed article bodies or secrets.

## Snapshot contract
The model ZIP contains no actual company feature matrix, no peer industry roster, no original feature engineering definitions and no actual linked article evidence. Do not use input_example.csv (synthetic) or the earlier headline lexicon v1 as the trained model's feature generator. The research team must provide the original 7X calculation implementation and the actual per-company features. Use identical definitions, scaling, observation window, source selection and coverage rules as training; audit first public revelation dates separately.
JSON root:
    {"model_id":"news-rf7-20261209","model_sha256":"9dfe281de23578e9cffb63cc0613daddb13b7313381957be9336131af278faf7","rows":[]}
Each row:
- ticker: string, 4–6 digits; period: target quarter YYYYQ1–YYYYQ4; one row per company-quarter.
- industry_code, industry_name: optional industry metadata, not required for score display.
- window_start, window_end: ISO calendar dates; end before target quarter starts.
- feature_spec_id, source_set_id: IDs of the original training-compatible feature definition and fixed source set.
- training_feature_parity_verified: true only after verifying against original extraction implementation.
- coverage_verified: true only after source coverage and entity matching checks.
- features: exactly negative_news_ratio, sentiment_mean, uncertainty_tone, litigious_tone, risk_event_count, sentiment_change, sentiment_volatility; numeric or null (the model's imputer handles partial missing values); all-null rows excluded.
- evidence (optional): list of {feature,published_date,title,excerpt,source_url,event_type,amount_text}; actual matched source records, excerpts only if permitted. Dates must fall in window. Amounts are source evidence, not independent RF7 features.

## UI and calculation
Dedicated forecast page: next calendar quarter by default; historical cutoff assessment selectable. The backend score is 100 * P(class=1), uncalibrated proxy. Frontend displays 1 + 0.99 * backend score on a 1–100 needle gauge; reference and contribution values are transformed consistently. No threshold badge or Y/N. Score attribution is exact fixed-reference Shapley with the fitted seven medians (128 coalition evaluations), not causal or global importance. Missing features use training medians and are marked. Display positive and negative points separately, preserving additivity. Evidence does not attribute monetary amounts to an untrained feature.
Peer ranking is not required or displayed, and is not computed on this dashboard request. The optional rank helper is retained for research.
GET /api/v1/financial/news-rf7/companies/{ticker}/{period}; Flask same-origin mirror /api/financial/news-rf7/companies/{ticker}/{period}. The forecast selector specifies a target quarter, not the type of an already published report. The snapshot observation end must not be after today's Taipei date or on/after the target quarter start. The endpoint reads verified feature snapshots only; it does not fetch live news or compute the original training-compatible features yet.
Test from fintrust_backend: python -m pytest tests/test_news_rf7_dashboard.py -q.


## Member watchlist and provenance UI
The forecast page includes a follow action using the existing authenticated member watchlist. Member dashboard requests batches of up to 50 tickers from POST /api/financial/news-rf7/watchlist (FastAPI /api/v1/financial/news-rf7/watchlist), using the same model, snapshot, target quarter and display_score mapping as the individual detail page. Missing data remains unavailable. The UI supports sorting, refreshing and opening details. This is not scheduled monitoring and does not generate new model-based email alerts or historical changes. Existing notification preferences remain independent.

Evidence accepts publisher and source_type (news/disclosure) and the original source_url. Actual linked records are grouped by publisher hostname; the official reference portals are explicitly not collection evidence. Links do not imply complete historical source coverage. The unfinished news verification page is removed from primary navigation, home shortcuts and search routing. Its original page and backend are retained; direct legacy URLs are not access-controlled.
