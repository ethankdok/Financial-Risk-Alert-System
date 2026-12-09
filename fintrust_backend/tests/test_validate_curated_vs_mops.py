from datetime import date

from scripts import validate_curated_vs_mops as v


def test_matches_within_one_day_and_flags_gaps():
    mops = {"8084": [(date(2020, 8, 8), "7月合併帳齡、收款及銷售情形"), (date(2021, 3, 20), "董事會通過109年度合併財務報告")]}
    cur = [dict(ticker="8084", published_date="2020-08-07", title="7月合併帳齡、收款及銷售情形", source_url="https://www.1458.com.tw/x"),
           dict(ticker="8084", published_date="2021-03-20", title="完全不同的標題", source_url="https://www.1458.com.tw/y"),
           dict(ticker="8084", published_date="2021-09-13", title="8月合併帳齡", source_url="https://www.moneydj.com/z"),
           dict(ticker="2358", published_date="2021-02-26", title="董事會決議辦理現金增資", source_url="https://www.cna.com.tw/a")]
    rows = v.compare(cur, mops, {"mops:8084:2020": "parsed_unreconciled", "mops:8084:2021": "parsed_unreconciled",
                                 "mops:2358:2021": "source_not_public_issuer"})
    assert [r["verdict"] for r in rows] == ["matched", "same_day_only", "not_in_mops", "no_mops_data"]
    s = v.summarize(rows)
    assert s["per_company"]["8084"]["matched"] == 1 and s["mops_repost_items_missing_from_mops"] == 1


def test_weekend_repost_shift_of_three_days_still_matches():
    mops = {"8084": [(date(2021, 9, 10), "公告本公司110年8月之合併帳齡、收款及銷售情形")]}
    cur = [dict(ticker="8084", published_date="2021-09-13", title="8月合併帳齡、收款及銷售情形", source_url="https://www.moneydj.com/z")]
    assert v.compare(cur, mops, {"mops:8084:2021": "parsed_unreconciled"})[0]["verdict"] == "matched"
