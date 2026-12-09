from datetime import datetime, timedelta

import numpy as np

from app.services import temporal_text_features as t
from scripts import body_features as b

# Bodies copied (shortened) from real MOPS detail pages.
MEETING = "主旨 公告本公司董事會決議召開109年度股東常會事宜 說明 1.董事會決議日期:109/03/19 2.股東會召開日期:109/06/22 4.召集事由一、報告事項:"
LIQ = "主旨 公告本公司108年2月份自結財務報表之高流動性資產、短期借款 說明 4.現金及約當現金（單位:仟元）:226,242 8.短期借款（單位仟元）:318,064"
COMMITTEE = "主旨 公告本公司董事會通過第四屆薪資報酬委員會委員 說明 1.發生變動日期:109/08/07 5.異動情形:任期屆滿 6.異動原因:第三屆任期屆滿"
GUARANTEE = "主旨 公告本公司為子公司背書保證 說明 1.事實發生日:110/05/10 2.交易對象:甲乙科技股份有限公司 3.與公司關係:子公司 4.金額:新台幣 150,000仟元，占淨值 35.2%"
BOARD = "主旨 董事會決議事項 說明 1.事實發生日:109/08/12 5.發生緣由: 一、通過訂定本公司民國109年盈餘轉增資配股除權暨增資基準日。"


def test_split_and_classify():
    assert b.split_body(MEETING)[0].startswith("公告本公司董事會決議召開")
    assert b.split_body("") == ("", "")
    assert b.classify("x", b.split_body(MEETING)[1] and MEETING)[1] is True
    topics, routine = b.classify("公告本公司108年2月份自結財務報表之高流動性資產", "")
    assert "routine_liquidity" in topics and routine
    topics, routine = b.classify("公告本公司為子公司背書保證", "關係人 子公司")
    assert "endorsement_guarantee" in topics and not routine


def test_title_is_not_enough_for_board_resolution():
    # headline alone says nothing; the body reveals a dividend/capital-increase resolution
    assert b.classify("董事會決議事項", "")[0] == []
    topics, _ = b.classify("董事會決議事項", b.split_body(BOARD)[1])
    assert "routine_dividend" in topics or "capital_change" in topics


def test_amounts_units():
    assert b.amounts_kntd("現金及約當現金（單位:仟元）:226,242") == [226242.0]
    assert b.amounts_kntd("新台幣 150,000仟元") == [150000.0]
    assert b.amounts_kntd("金額 3億元") and abs(b.amounts_kntd("金額 3億")[0] - 300000.0) < 1e-6


def test_cosine_jsd_identity_and_change():
    a = "本公司董事會決議通過盈餘分配案及召開股東常會" * 20
    c, j = b.cosine_jsd(a, a)
    assert abs(c - 1) < 1e-9 and abs(j) < 1e-9
    other = "法院受理訴訟求償並遭檢調搜索扣押帳戶資金短缺" * 20
    c2, j2 = b.cosine_jsd(a, other)
    assert c2 < 0.5 and j2 > 0.5
    assert np.isnan(b.cosine_jsd("短", "短")[0])


def _ev(day, title, text, cutoff):
    ts = (cutoff - timedelta(days=day)).isoformat()
    return {"title": title, "text": text, "published_at": ts, "source": "mops", "topics": []}


def test_body_asof_windows_and_no_future():
    cutoff = datetime.fromisoformat("2020-09-30T23:59:59+08:00")
    evs = [_ev(10, "公告本公司為子公司背書保證", GUARANTEE, cutoff),
           _ev(40, "公告本公司董事會決議召開109年度股東常會事宜", MEETING, cutoff),
           _ev(200, "公告本公司108年2月份自結財務報表之高流動性資產", LIQ, cutoff),
           _ev(-5, "訴訟 起訴 法院", "主旨 訴訟 說明 起訴", cutoff)]  # published after the cutoff: must be ignored
    f = b.body_asof(evs, cutoff)
    assert f["bd_w30_nonroutine"] == 1 and f["bd_w30_cat_endorsement_guarantee"] == 1
    assert f["bd_w30_cat_litigation_regulatory"] == 0 and f["bd_w365_cat_litigation_regulatory"] == 0
    assert f["bd_w90_nonroutine"] == 1 and f["bd_w365_nonroutine"] == 1
    assert f["bd_w365_cat_routine_meeting"] == 1 and f["bd_w365_cat_routine_liquidity"] == 1
    assert abs(f["bd_w30_amount_log10_max"] - np.log10(150000)) < 1e-9
    assert f["bd_w30_pct_max"] == 35.2 and f["bd_w30_related_flag"] == 1
    assert set(f) == set(b.body_columns())


def test_body_asof_empty():
    cutoff = datetime.fromisoformat("2020-09-30T23:59:59+08:00")
    f = b.body_asof([], cutoff)
    assert f["bd_w90_nonroutine"] == 0 and np.isnan(f["bd_w90_tone_neg"])


def _bev(i, title, date, body):
    return {"id": f"e{i}", "title": title, "published_at": f"{date}T10:00:00+08:00", "body_text": body}


def test_select_bodies_same_rule_for_everyone():
    cutoff = datetime(2020, 9, 30, 23, 59, tzinfo=t.TZ)
    long_body = GUARANTEE + " 補充說明" * 10
    evs = [_bev(1, "公告本公司為子公司背書保證", "2020-09-01", long_body),
           _bev(2, "公告本公司為子公司背書保證", "2020-09-01", long_body),        # same day, same body: once
           _bev(3, "公告本公司為子公司背書保證", "2020-08-01", "短"),             # stub: dropped
           _bev(4, "公告本公司董事會決議召開股東常會", "2020-07-01", long_body),   # routine title: not a risk title
           _bev(5, "公告本公司資金貸與他人", "2020-06-01", long_body + "甲"),
           _bev(6, "公告本公司資金貸與他人", "2020-05-01", long_body + "乙"),
           _bev(7, "公告本公司資金貸與他人", "2019-06-01", long_body + "丙")]
    assert b.select_bodies(evs, cutoff, cap=10) == {"e1", "e5", "e6"}  # e7 is older than 365 days
    assert b.select_bodies(evs, cutoff, cap=2) == {"e1", "e5"}  # newest first
    out = b.body_asof(evs, cutoff, cap=2)
    assert out["bd_n_bodies"] == 2


def test_body_text_is_read_from_body_text_field():
    cutoff = datetime(2020, 9, 30, 23, 59, tzinfo=t.TZ)
    ev = _bev(1, "公告本公司為子公司背書保證", "2020-09-01", GUARANTEE)
    assert b.body_asof([ev], cutoff)["bd_n_bodies"] == 1

