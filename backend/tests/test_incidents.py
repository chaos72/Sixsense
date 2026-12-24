"""재발 방지 시험 (v2.6) — 2026-09 에 실제로 일어난 사고 하나마다 시험 하나 이상.

시험 이름의 사고 번호는 CHANGELOG 버전과 대응한다. 새 사고가 나면 여기에 시험을 먼저 추가한다.
외부 API·Gemini 는 가짜 응답으로 대체 — 인터넷 없이 수 초 안에 끝난다.
"""
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

from conftest import FakeResponse


def _rows(pairs):
    return [{"week": w, "value": v} for w, v in pairs]


# ───────────── v2.3.2 · 과거 값이 실행마다 바뀌던 사고 (B-6 이틀 사이 38주 중 29주 변경) ─────────────
def test_v232_마감된_주는_새_값이_와도_바뀌지_않음(ac, write_signal_file, monkeypatch):
    write_signal_file("B-6", _rows([("2026-09-07", 0.8), ("2026-09-14", 0.5)]), finalThrough="2026-09-14")
    monkeypatch.setattr(ac, "_last_completed_week", lambda: "2026-09-14")
    merged, _ = ac._merge_frozen("B-6", _rows([("2026-09-07", -0.9), ("2026-09-14", -0.9), ("2026-09-21", 0.1)]))
    got = {r["week"]: r["value"] for r in merged}
    assert got["2026-09-07"] == 0.8 and got["2026-09-14"] == 0.5 and got["2026-09-21"] == 0.1


def test_v232_마감된_오래된_빈_주는_나중에_끼워넣지_않음(ac, write_signal_file, monkeypatch):
    write_signal_file("B-6", _rows([("2026-09-14", 0.5)]), finalThrough="2026-09-14")
    monkeypatch.setattr(ac, "_last_completed_week", lambda: "2026-09-14")
    merged, _ = ac._merge_frozen("B-6", _rows([("2025-07-07", 0.3)]))
    assert "2025-07-07" not in {r["week"] for r in merged}


def test_v232_첫_실행은_새_데이터를_그대로_씀(ac):
    merged, meta = ac._merge_frozen("B-9", _rows([("2026-09-14", 1.0)]))
    assert merged == _rows([("2026-09-14", 1.0)]) and meta["finalThrough"]


# ───────────── v2.5 오류1 · 채점 실패 주가 영구 빈칸이 되던 사고 ─────────────
def test_v25_실패한_주는_다음_실행에서_채워지고_그_뒤엔_고정(ac, write_signal_file, monkeypatch):
    write_signal_file("B-6", _rows([("2026-09-14", 0.5)]), finalThrough="2026-09-14")
    monkeypatch.setattr(ac, "_last_completed_week", lambda: "2026-09-21")
    merged, meta = ac._merge_frozen("B-6", _rows([("2026-09-28", 0.4)]))          # 9/21 채점 실패
    write_signal_file("B-6", merged, finalThrough=meta["finalThrough"])
    monkeypatch.setattr(ac, "_last_completed_week", lambda: "2026-09-28")
    merged, meta = ac._merge_frozen("B-6", _rows([("2026-09-21", 0.7)]))          # 다음 실행에서 성공
    assert {r["week"]: r["value"] for r in merged}.get("2026-09-21") == 0.7
    write_signal_file("B-6", merged, finalThrough=meta["finalThrough"])
    merged, _ = ac._merge_frozen("B-6", _rows([("2026-09-21", -0.9)]))           # 채워진 뒤엔 고정
    assert {r["week"]: r["value"] for r in merged}["2026-09-21"] == 0.7


def test_v25_전부_마감되면_Gemini를_부르지_않음(ac, write_signal_file, monkeypatch):
    write_signal_file("B-6", _rows([("2026-09-14", 0.5)]), finalThrough="2026-12-28")
    entry = {"published_parsed": time.struct_time((2026, 9, 15, 0, 0, 0, 1, 258, 0)), "title": "HBM demand", "summary": ""}
    monkeypatch.setattr(ac.feeds, "get_feed", lambda url, **k: _feed([entry]))
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "START_D", date(2026, 1, 1))
    calls = []
    monkeypatch.setattr(ac, "_llm_sentiment", lambda *a, **k: calls.append(1) or 0.5)
    data, _, _ = ac._collect_ir_news_sentiment("B-6", "HBM", "HBM mix")
    assert calls == [] and data == []


def test_v232_Gemini가_전부_실패하면_키워드로_채우지_않고_파일_유지(ac, write_signal_file, monkeypatch):
    before = write_signal_file("B-6", _rows([("2026-09-14", 0.5)]), finalThrough="2026-09-07")
    entry = {"published_parsed": time.struct_time((2026, 9, 15, 0, 0, 0, 1, 258, 0)), "title": "HBM growth surge", "summary": ""}
    monkeypatch.setattr(ac.feeds, "get_feed", lambda url, **k: _feed([entry]))
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "START_D", date(2026, 1, 1))

    def boom(*a, **k):
        raise EnvironmentError("Gemini 모의 실패")
    monkeypatch.setattr(ac, "_llm_sentiment", boom)
    monkeypatch.setitem(ac.COLLECTORS, "B-6", lambda: ac._collect_ir_news_sentiment("B-6", "HBM", "HBM mix"))
    r = ac.run_one("B-6")
    assert r["status"] == "needs_setup"
    assert json.loads((ac.HIST_DIR / "B-6.json").read_text())["data"] == before["data"]


# ───────────── v2.3.2 · 월간 통계가 실행 요일에 따라 다른 달 값을 넣던 사고 ─────────────
def test_v232_월간_통계는_목요일_금요일_실행_결과가_같음(ac, monkeypatch):
    monthly = [(date(2026, 4, 1), 1.0), (date(2026, 5, 1), 2.0)]
    out = []
    for end in (date(2026, 9, 24), date(2026, 9, 25)):
        monkeypatch.setattr(ac, "END_D", end)
        out.append(ac._ffill_monthly_to_weekly(monthly, start="2026-03-30"))
    assert out[0] == out[1]
    assert all(date.fromisoformat(r["week"]).weekday() == 0 for r in out[0])


# ───────────── v2.5 오류6 · 기준 날짜가 컴퓨터 현지 시간이던 사고 ─────────────
def test_v25_기준_날짜는_UTC(monkeypatch):
    """한국 월요일 새벽(UTC 로는 일요일)에 돌려도 끝나지 않은 주를 마감하지 않도록 기준 날짜는 UTC.
    현지 날짜와 UTC 날짜가 다른 순간을 흉내 내 모듈을 다시 읽고, UTC 날짜를 쓰는지 확인한다."""
    import importlib
    import auto_collectors
    monkeypatch.delenv("SIXSENSE_END", raising=False)

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):                       # UTC 로는 일요일 20:00, 한국은 월요일 05:00
            base = datetime(2026, 9, 27, 20, 0, tzinfo=timezone.utc)
            return base if tz is not None else base.replace(tzinfo=None) + (datetime(2026, 9, 28, 5) - datetime(2026, 9, 27, 20))

    class FakeDate(date):
        @classmethod
        def today(cls):
            return date(2026, 9, 28)                 # 현지(한국) 날짜
    import datetime as dtmod
    monkeypatch.setattr(dtmod, "datetime", FakeDT)
    monkeypatch.setattr(dtmod, "date", FakeDate)
    try:
        m = importlib.reload(auto_collectors)
        assert m.END_D == date(2026, 9, 27)           # UTC 날짜 (현지 날짜 9/28 이 아님)
    finally:
        monkeypatch.undo()
        importlib.reload(auto_collectors)


# ───────────── v2.5 오류2 · B-7·B-3 진행 중인 주가 0 으로 표시되던 사고 ─────────────
def test_v25_HN_점수는_끝난_주까지만_저장(ac, monkeypatch):
    monkeypatch.setattr(ac, "END_D", date(2026, 9, 21))       # 월요일 정기 실행
    monkeypatch.setattr(ac, "END", "2026-09-21")
    monkeypatch.setattr(ac, "START_D", date(2026, 8, 3))
    monkeypatch.setattr(ac, "START", "2026-08-03")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac.requests, "get", lambda *a, **k: FakeResponse(
        {"hits": [{"created_at": "2026-09-15T10:00:00Z", "points": 5}]}))
    data, _, _ = ac.collect_B7_bom_hn()
    assert data[-1]["week"] == "2026-09-14" and data[-1]["value"] > 0
    data, _, _ = ac.collect_B3_reddit()
    assert max(r["week"] for r in data) == "2026-09-14"


def test_v25_HN_검색어_하나라도_실패하면_일부_합계를_저장하지_않음(ac, monkeypatch):
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        return FakeResponse({"hits": []}, status=500 if calls["n"] == 2 else 200)
    monkeypatch.setattr(ac.requests, "get", flaky)
    with pytest.raises(requests.exceptions.HTTPError):
        ac.collect_B7_bom_hn()


# ───────────── v2.4.1 · A-4 가 엉뚱한 표의 임의 행(약 492만)이던 사고 ─────────────
GOOD_A4 = [{"PRD_DE": "202606", "DT": "88.7", "ITM_NM": "생산자제품 재고지수(원지수)", "C2_NM": "반도체 제조업"}]


@pytest.mark.parametrize("payload,ok", [
    (GOOD_A4, True),
    ([{"PRD_DE": "202606", "DT": "4923610", "ITM_NM": "품목별재고량", "C2_NM": "칼라강판"}], False),
    (GOOD_A4 + [dict(GOOD_A4[0], DT="90")], False),
    ([], False),
    ({"err": "20", "errMsg": "인증키 오류"}, False),
], ids=["정상", "엉뚱한_표", "같은_달_여러_행", "빈_응답", "오류_응답"])
def test_v241_A4_응답이_반도체_재고지수가_아니면_저장하지_않음(ac, monkeypatch, payload, ok):
    monkeypatch.setenv("KOSIS_API_KEY", "test")
    monkeypatch.setattr(ac.requests, "get", lambda *a, **k: FakeResponse(payload))
    if ok:
        data, _, src = ac.collect_A4_kosis()
        assert data and "반도체" in src
    else:
        with pytest.raises(RuntimeError):
            ac.collect_A4_kosis()


# ───────────── v2.5.1 · 관세청 차단을 '서비스 활성화 확인'으로 잘못 안내 / v2.5 · 네트워크 오류를 '설정 필요'로 ─────────────
def test_v251_A3_전부_연결_실패면_네트워크_오류로_보고(ac, monkeypatch):
    monkeypatch.setenv("KCS_API_KEY", "test")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)

    def blocked(*a, **k):
        raise requests.exceptions.ConnectionError("Max retries exceeded")
    monkeypatch.setattr(ac.requests, "get", blocked)
    r = ac.run_one("A-3")
    assert r["status"] == "failed" and "네트워크" in r["reason"]


def test_v25_run_one은_네트워크_오류와_설정_오류를_구분(ac, monkeypatch):
    def net():
        raise requests.exceptions.ConnectionError("Connection aborted")

    def cfg():
        raise EnvironmentError("환경변수 X 미설정")
    monkeypatch.setitem(ac.COLLECTORS, "T-net", net)
    monkeypatch.setitem(ac.COLLECTORS, "T-cfg", cfg)
    assert ac.run_one("T-net")["status"] == "failed"
    assert ac.run_one("T-cfg")["status"] == "needs_setup"


# ───────────── v2.3.1 · A-1 '70/30' 이 실제로는 TSMC 98% 이던 사고 ─────────────
def test_v231_A1은_각각_정규화한_뒤_70_30(ac, monkeypatch):
    series = {"TSM": {"2026-01-05": 200.0, "2026-01-12": 400.0}, "UMC": {"2026-01-05": 10.0, "2026-01-12": 10.0}}
    for i in range(10):                                   # 공통 주 10주 이상 필요
        w = pd.Timestamp("2026-01-19") + pd.Timedelta(weeks=i)
        series["TSM"][w.date().isoformat()] = 400.0
        series["UMC"][w.date().isoformat()] = 10.0
    monkeypatch.setattr(ac, "_yf_weekly", lambda t, start=None: series[t])
    data, _, _ = ac.collect_A1_taiwan_foundry()
    v = {r["week"]: r["value"] for r in data}
    assert v["2026-01-05"] == pytest.approx(100.0)
    assert v["2026-01-12"] == pytest.approx(0.7 * 200 + 0.3 * 100)   # TSM 2배, UMC 그대로 → 170


# ───────────── v2.4 / v2.5 · 불합격 이유 설명의 숫자 안전장치 오판 ─────────────
FACTS = {"데이터_주수": 67, "현재_지수_pt": 750.43, "합격기준_p": 0.05,
         "방식A": {"모델_평균오차_pct": 33.84, "기준선_평균오차_pct": 15.69, "p값": 0.686,
                 "지금_4주뒤_예측_pt": 749.25, "지금_4주뒤_예측_변화_pct": -3.12},
         "방식B": {"지금_4주뒤_예측_변화_pct": 10.37}}


@pytest.mark.parametrize("text,ok", [
    ("오차 33.84%, 기준선 15.69%", True),
    ("오차 33.8%와 15.7%", True),
    ("p값은 0.686입니다.", True),
    ("p값은 0.7입니다.", False),               # v2.4: 0.146 → 0.1 로 줄여 쓴 문장을 통과시켰던 사고
    ("정확도는 85%", False),
    ("18.15%포인트 더 틀렸다", False),
    ("1,200번", False),
    ("749.3 pt", True),                        # v2.4.1: 749.25 반올림을 거부했던 사고
    ("727.7pt로 하락할 것", False),            # 입력에 없는 수준값
    ("749.25pt로 하락할 것", True),            # v2.5: 수준값 뒤 '하락'을 거부했던 사고
    ("-3.12%", True), ("+3.12%", False), ("-10.37%", False),
    ("3.12% 하락", True), ("3.12% 상승", False), ("10.37% 절감", False), ("10.37% 상승", True),
])
def test_v24_v25_숫자_안전장치(text, ok):
    from build_insight import unknown_numbers
    assert (not unknown_numbers(text, FACTS)) == ok


def test_v25_설명에_틀린_숫자가_있으면_한_번_다시_쓰게_하고_두_번_틀리면_표시_안_함(tmp_path, monkeypatch):
    import build_insight as bi
    v = {"dataWeeks": 67, "current": {"week": "2026-09-21", "value": 750.43}, "verdict": "불합격",
         "passRule": "r", "baseline": "b", "variants": [
             {"name": "방식", "overall": {"n": 231, "modelMape": 33.84, "naiveMape": 15.69, "winRate": 15.2,
                                          "pValue": 0.686, "dirAcc": 32.0, "alwaysUpDirAcc": 70.6, "underRate": 92.2},
              "procurement": {"modelPct": 9.31, "waitCount": 33, "waitCorrect": 7},
              "forecast": [{"h": 4, "value": 749.25, "changePct": -3.12}]}]}
    f = tmp_path / "v.json"
    f.write_text(json.dumps(v, ensure_ascii=False))
    monkeypatch.setattr(bi, "VALIDATION", f)
    seq = [({"explanation": "4주 뒤 예측은 727.7 pt"}, "모의"), ({"explanation": "4주 뒤 예측은 749.3 pt"}, "모의")]
    monkeypatch.setattr(bi, "call_gemini", lambda p: seq.pop(0))
    r = bi.explain_validation()
    assert r["status"] == "ok" and r["attempts"] == 2
    seq2 = [({"explanation": "727.7 pt"}, "모의"), ({"explanation": "728.9 pt"}, "모의")]
    monkeypatch.setattr(bi, "call_gemini", lambda p: seq2.pop(0))
    assert bi.explain_validation()["status"] == "rejected"


# ───────────── v2.5 · p값(부호검정)이 겹치는 예측을 독립으로 보아 작게 나오던 사고 ─────────────
def test_v25_DM_검정_정답():
    from honest_backtest import dm_test_p
    rng = np.random.default_rng(0)
    base = np.abs(rng.normal(10, 3, 33))
    assert dm_test_p(base * 0.5, base, 4) < 0.01       # 모델이 확실히 나음
    assert dm_test_p(base * 1.5, base, 4) > 0.99       # 모델이 확실히 못함
    assert dm_test_p(base, base, 4) >= 0.05            # 같으면 합격 아님


# ───────────── v2.4 · 지금 예측이 검증과 다른 모델이거나 미래 정보를 쓰면 안 됨 ─────────────
def test_v24_지금_예측은_검증과_같은_모델이고_정답_확정_구간으로만_학습(monkeypatch):
    import honest_backtest as hb
    n = 40
    idx = pd.date_range("2025-06-16", periods=n, freq="W-MON")
    y = pd.Series(np.linspace(100, 200, n), index=idx)
    X = pd.DataFrame({"f": np.arange(n, dtype=float)}, index=idx)
    seen = []

    class Spy:
        def fit(self, Xt, yt):
            seen.append(len(Xt))
            assert not yt.isna().any()
        def predict(self, Xp):
            return np.array([0.0])
    monkeypatch.setattr(hb, "_model", lambda: Spy())
    fc = hb.current_forecast(X, y, "return")
    assert [f["h"] for f in fc] == list(range(1, hb.H_MAX + 1))
    assert seen == [n - h for h in range(1, hb.H_MAX + 1)]     # h 주 뒤 정답이 있는 행만
    assert all(date.fromisoformat(f["week"]).weekday() == 0 for f in fc)


# ───────────── v2.5 · 뉴스 단계가 LLM 번호 "3" 에서 멈추던 사고 ─────────────
@pytest.mark.parametrize("v,exp", [(3, 2), ("3", 2), ("N3", 2), ("E10", 9), ("n 7", 6),
                                   (None, -1), ("x", -1), (0, -1), (True, -1)])
def test_v25_v26_LLM_기사_번호_해석(v, exp):
    """v2.5: 번호 "3" 에서 멈춤 → v2.6: 지시문이 'N3' 형식이라 v2.5 수정이 10건을 조용히 0건으로 만든 사고."""
    from collect_news_events import _as_index
    assert _as_index(v) == exp


def test_v26_N_번호로_온_Gemini_뉴스가_모두_살아남음(monkeypatch):
    import collect_news_events as cne
    pool = [{"date": "2026-09-2%d" % i, "title": f"DRAM news {i}", "source": "src", "summary": "s", "link": ""}
            for i in range(10)]
    enriched = [{"idx": f"N{i + 1}", "tone": "pos", "score": 0.5, "title_ko": f"메모리 뉴스 {i}",
                 "summary_ko": "요약"} for i in range(10)]
    assert len(cne.merge_news_only(enriched, pool)) == 10


# ───────────── v2.3.1 · 기준금리·월간 통계를 '갱신 중단'으로 잘못 경보 ─────────────
def test_v231_신선도_기준은_신호_주기별():
    from build_frontend_data import frozen_limit, freshness
    assert frozen_limit("macro-fed") is None
    assert frozen_limit("A-3") == 17 and frozen_limit("A-2") == 26 and frozen_limit("B-6") == 8
    rows = _rows([(f"2026-{m:02d}-{d:02d}", 1.0) for m, d in [(6, 1), (6, 8), (6, 15), (6, 22), (6, 29),
                                                              (7, 6), (7, 13), (7, 20), (7, 27), (8, 3)]])
    assert freshness(rows, "2026-09-24", "2026-09-24", "macro-fed")["stale"] is False
    assert freshness(rows, "2026-09-24", "2026-09-24", "B-6")["stale"] is True


# ───────────── v2.6 장치 2 · 값이 그 지표가 맞는지 자동 검사 ─────────────
def test_v26_A4에_492만이_들어오면_자동_검사가_잡음():
    from data_checks import check_payload
    bad = {"source": "KOSIS 반도체 재고지수", "data": _rows([("2026-09-14", 4923610.0)])}
    good = {"source": "KOSIS 광업제조업동향조사 반도체 제조업(C261) 생산자제품 재고지수", "data": _rows([("2026-09-14", 106.5)])}
    assert any("정상 범위" in p for p in check_payload("A-4", bad))
    assert check_payload("A-4", good) == []


def test_v26_출처가_다른_표면_자동_검사가_잡음():
    from data_checks import check_payload
    wrong = {"source": "KOSIS 품목별 광공업 생산·출하·재고·내수·수출량", "data": _rows([("2026-09-14", 100.0)])}
    assert any("출처" in p for p in check_payload("A-4", wrong))


def test_v26_월요일_아닌_날짜_중복_무한대를_잡음():
    from data_checks import check_payload
    assert any("월요일" in p for p in check_payload("B-6", {"source": "Google News", "data": _rows([("2026-09-13", 0.1)])}))
    assert any("두 번" in p for p in check_payload("B-6", {"source": "Google News", "data": _rows([("2026-09-14", 0.1), ("2026-09-14", 0.2)])}))
    assert any("무한대" in p for p in check_payload("B-6", {"source": "Google News", "data": _rows([("2026-09-14", float("inf"))])}))


def test_v26_자동_검사에_걸린_신호는_화면_요약_검증에서_제외(monkeypatch):
    import build_frontend_data as bfd
    import data_checks
    monkeypatch.setattr(data_checks, "check_all", lambda: {"A-4": ["정상 범위 밖"]})
    inv = bfd.invalid_signals()
    assert "A-4" in inv and "자동 데이터 검사 실패" in inv["A-4"]


def test_v26_화면_데이터_뉴스_0건을_잡음(tmp_path):
    from data_checks import check_frontend_data
    d = {"history": [], "collection": {}, "validation": None, "news": [], "events": [{"a": 1}]}
    f = tmp_path / "data.js"
    f.write_text("export const SIXSENSE_DATA = " + json.dumps(d) + ";\n")
    assert any("뉴스 0건" in p for p in check_frontend_data(f))


def test_v25_화면_데이터_예측_기준_주_불일치를_잡음(tmp_path):
    from data_checks import check_frontend_data
    d = {"history": [{"date": "2026-09-21", "value": 1}], "collection": {},
         "validation": {"current": {"week": "2026-09-14"}, "variants": [{"key": "return", "forecast": [{"h": 1}], "pass": False}]}}
    f = tmp_path / "data.js"
    f.write_text("export const SIXSENSE_DATA = " + json.dumps(d) + ";\n")
    assert any("기준 주" in p for p in check_frontend_data(f))


# ───────────── v2.6.1 · A-3 8월 1건 시간 초과 → 7월 값으로 되돌아가 배포된 사고 (2026-09-27 미국 서버) ─────────────
def test_v261_A3_한_달이라도_연결_실패면_전체_실패(ac, monkeypatch):
    monkeypatch.setenv("KCS_API_KEY", "test")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "END_D", date(2026, 9, 25))
    calls = {"n": 0}

    def flaky(url, params=None, timeout=None):
        calls["n"] += 1
        if params["strtYymm"] == "202608":
            raise requests.exceptions.ReadTimeout("Read timed out")
        return FakeResponse({"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [{"hsCode": "8542321010", "expDlr": "1000000000"}]}}}})
    monkeypatch.setattr(ac.requests, "get", flaky)
    r = ac.run_one("A-3")
    assert r["status"] == "failed" and "네트워크" in r["reason"]
    assert not (ac.HIST_DIR / "A-3.json").exists()           # 일부 달만으로 저장하지 않음


def test_v261_최신_관측이_후퇴하면_저장하지_않고_기존_값_유지(ac, write_signal_file, monkeypatch):
    old = write_signal_file("A-3", _rows([("2026-07-06", 13.5e9), ("2026-08-03", 15.7e9), ("2026-08-10", 15.7e9)]))
    monkeypatch.setitem(ac.COLLECTORS, "A-3", lambda: (_rows([("2026-07-06", 13.5e9), ("2026-08-03", 13.5e9),
                                                                ("2026-08-10", 13.5e9)]), "real", "관세청 854232"))
    r = ac.run_one("A-3")
    assert r["status"] == "failed" and "후퇴" in r["reason"]
    assert json.loads((ac.HIST_DIR / "A-3.json").read_text())["data"] == old["data"]


def test_v261_정상_갱신은_후퇴_검사를_통과(ac, write_signal_file, monkeypatch):
    write_signal_file("A-7", _rows([("2026-09-07", 6.5), ("2026-09-14", 6.6)]))
    monkeypatch.setitem(ac.COLLECTORS, "A-7", lambda: (_rows([("2026-09-07", 6.5), ("2026-09-14", 6.6),
                                                                ("2026-09-21", 6.7)]), "real", "HG=F"))
    assert ac.run_one("A-7")["status"] == "ok"


# ───────────── v2.6.2 · 뉴스 피드 일부가 조용히 실패해도 나머지로 점수를 내 저장하던 위험 (B-2, B-1·B-5·B-6) ─────────────
# feedparser 는 연결이 끊겨도 오류를 내지 않고 빈 결과(응답 코드 없음)를 돌려준다.
def _feed(entries, status=200, bozo=False):
    return type("F", (), {"entries": entries, "status": status, "bozo": bozo, "get": lambda self, k, d=None: getattr(self, k, d)})()


def _news_entry(title="DRAM memory surge growth"):
    return {"published_parsed": time.struct_time((2026, 9, 22, 0, 0, 0, 1, 265, 0)), "title": title, "summary": ""}


def test_v262_B2_피드_하나라도_연결_실패면_저장하지_않고_기존_값_유지(ac, write_signal_file, monkeypatch):
    old = write_signal_file("B-2", _rows([("2026-09-14", 0.1)]), finalThrough="2026-09-07")
    urls = []

    def flaky(url, **k):
        urls.append(url)
        return _feed([], status=None) if len(urls) == 3 else _feed([_news_entry()])   # 3번째 피드만 연결 실패
    monkeypatch.setattr(ac.feeds, "get_feed", flaky)
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "START_D", date(2026, 1, 1))
    r = ac.run_one("B-2")
    assert r["status"] == "failed" and "피드" in r["reason"], r
    assert json.loads((ac.HIST_DIR / "B-2.json").read_text())["data"] == old["data"]


def test_v262_B2_경고_표시만_있고_기사가_있는_피드는_정상(ac, monkeypatch):
    monkeypatch.setattr(ac.feeds, "get_feed", lambda url, **k: _feed([_news_entry()], bozo=True))   # Digitimes 실측과 같은 모양
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "START_D", date(2026, 1, 1))
    assert ac.run_one("B-2")["status"] == "ok"


def test_v262_B6_공통_수집기도_피드_하나라도_실패면_전체_실패(ac, write_signal_file, monkeypatch):
    old = write_signal_file("B-6", _rows([("2026-09-14", 0.5)]), finalThrough="2026-09-07")
    urls = []

    def flaky(url, **k):
        urls.append(url)
        return _feed([], status=500) if len(urls) == 2 else _feed([_news_entry()])
    monkeypatch.setattr(ac.feeds, "get_feed", flaky)
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "START_D", date(2026, 1, 1))
    monkeypatch.setattr(ac, "_llm_sentiment", lambda *a, **k: 0.3)
    monkeypatch.setitem(ac.COLLECTORS, "B-6", lambda: ac._collect_ir_news_sentiment("B-6", "HBM", "HBM mix"))
    r = ac.run_one("B-6")
    assert r["status"] == "failed" and "피드" in r["reason"], r
    assert json.loads((ac.HIST_DIR / "B-6.json").read_text())["data"] == old["data"]


def test_v262_피드_판정_경계(ac):
    assert ac._feed_failed(_feed([], status=None)) and ac._feed_failed(_feed([], status=404))
    assert ac._feed_failed(_feed([], bozo=True))                        # 읽기 실패 + 기사 0건 → 실패
    assert ac._feed_failed(_feed([_news_entry()], bozo=True)) is None   # 경고만 있고 기사 있음 → 정상 (Digitimes)
    assert ac._feed_failed(_feed([_news_entry()], status=302)) is None  # 주소 이동 후 정상 (구글 뉴스 zh-TW)
    assert ac._feed_failed(_feed([], status=200)) is None               # 검색 결과가 정말 없는 경우 → 정상


# ───────────── v2.6.2 · 후퇴 방지 장치 오탐 — 진행 중인 주 값이 우연히 전주와 같자 B-2 저장 거부 (2026-09-27 미국 서버) ─────────────
def test_v262_주간_신호의_이번주_값이_전주와_같아도_정상_저장(ac, write_signal_file, monkeypatch):
    write_signal_file("B-2", _rows([("2026-09-14", 0.0889), ("2026-09-21", 0.087)]), finalThrough="2026-09-14")
    monkeypatch.setattr(ac, "_last_completed_week", lambda: "2026-09-14")
    monkeypatch.setitem(ac.COLLECTORS, "B-2", lambda: (_rows([("2026-09-14", 0.0889), ("2026-09-21", 0.0889)]),
                                                        "real", "Google News RSS"))
    r = ac.run_one("B-2")
    assert r["status"] == "ok", r
    assert json.loads((ac.HIST_DIR / "B-2.json").read_text())["data"][-1] == {"week": "2026-09-21", "value": 0.0889}


def test_v262_월간_값을_이어_붙이는_수집기는_모두_월간_목록에_있음(ac):
    """후퇴 방지 두 번째 검사·신선도 판정이 MONTHLY_SIGNALS 에 의존 — 새 월간 수집기를 목록에 안 넣으면 보호가 조용히 사라진다."""
    import ast
    import inspect
    from build_frontend_data import MONTHLY_SIGNALS, QUARTERLY_SIGNALS
    ffill = set()
    for sid, fn in ac.COLLECTORS.items():
        calls = {n.func.id for n in ast.walk(ast.parse(inspect.getsource(fn)))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        if "_ffill_monthly_to_weekly" in calls:
            ffill.add(sid)
    assert ffill, "월간 수집기를 하나도 못 찾음 — 시험이 헛돎"
    assert ffill <= MONTHLY_SIGNALS | QUARTERLY_SIGNALS, ffill - (MONTHLY_SIGNALS | QUARTERLY_SIGNALS)


# ───────────── v2.6.3 · 피드 대기 시간 제한 없음 — 응답 없는 피드 하나가 주간 작업 전체를 붙잡을 수 있었음 ─────────────
def _local_feed_server(mode, total=10.0):
    """내 컴퓨터 안(127.0.0.1)의 진짜 HTTP 서버. drip: 0.3초마다 1바이트씩 total 초 동안, hang: 아무것도 안 보내고 total 초 대기,
    rel: 상대 주소 링크가 든 정상 RSS. 가짜 시계가 아니라 실제 소켓으로 시험한다 (v2.6.3 — 가짜가 현실과 달라 빈틈을 놓쳤음)."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                if mode == "hang":
                    time.sleep(total)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.end_headers()
                if mode == "rel":
                    self.wfile.write(b'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>t</title>'
                                     b'<item><title>DRAM</title><link>/news/1</link>'
                                     b'<pubDate>Tue, 22 Sep 2026 00:00:00 GMT</pubDate></item></channel></rss>')
                    return
                t0 = time.time()
                while time.time() - t0 < total:
                    self.wfile.write(b"<")
                    self.wfile.flush()
                    time.sleep(0.3)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.mark.parametrize("mode", ["drip", "hang"])
def test_v263_느리거나_응답_없는_피드는_전체_제한_시간에_중단(mode, monkeypatch):
    import feeds
    srv, base = _local_feed_server(mode)
    monkeypatch.setattr(feeds, "TOTAL_TIMEOUT", 1)
    t0 = time.time()
    try:
        with pytest.raises(requests.exceptions.Timeout):
            feeds.get_feed(base + "/feed")
        assert time.time() - t0 < 3, f"제한 1초인데 {time.time() - t0:.1f}초"
    finally:
        srv.shutdown()


def test_v263_상대_주소_링크는_최종_주소_기준으로_풀림():
    import feeds
    srv, base = _local_feed_server("rel")
    try:
        f = feeds.get_feed(base + "/feed")
        assert f.get("status") == 200 and [e.link for e in f.entries] == [base + "/news/1"]
    finally:
        srv.shutdown()


def test_v263_신호_피드는_첫_실패에서_바로_멈춤(ac, monkeypatch):
    calls = []

    def fake(url, **k):
        calls.append(url)
        if len(calls) == 2:
            raise requests.exceptions.ReadTimeout("모의 시간 초과")
        return _feed([_news_entry()])
    monkeypatch.setattr(ac.feeds, "get_feed", fake)
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    with pytest.raises(requests.exceptions.ConnectionError):
        ac._fetch_feeds([f"https://x/{i}" for i in range(5)], "B-2", pause=0)
    assert len(calls) == 2                                  # 3~5번째는 기다리지 않음


def test_v263_뉴스_목록은_시간_예산을_넘으면_남은_피드를_건너뛰고_받은_기사는_유지(monkeypatch):
    import collect_news_events as cne
    today = date.today()
    clock = {"t": 0.0}

    def fake(url, **k):
        clock["t"] += 200.0                                 # 피드 하나에 200초 걸린 것으로
        return _feed([{"published_parsed": time.struct_time((today.year, today.month, today.day, 0, 0, 0, 0, 1, 0)),
                       "title": f"Samsung HBM memory {url[-1]} - Reuters", "summary": "", "link": "https://x"}])
    monkeypatch.setattr(cne.feeds, "get_feed", fake)
    monkeypatch.setattr(cne.time, "sleep", lambda s: None)
    monkeypatch.setattr(cne.time, "monotonic", lambda: clock["t"])
    got = cne.fetch_entries([f"https://f/{i}" for i in range(6)])
    assert 1 <= len(got) < 6, len(got)                      # 예산 안에서 받은 것만, 전부는 아님


def test_v263_시험_중_외부_인터넷_접속은_막힘():
    import socket
    with pytest.raises(OSError, match="외부 인터넷"):
        socket.create_connection(("example.com", 80), timeout=2)


def test_v263_B2_피드_시간_초과면_저장하지_않고_기존_값_유지(ac, write_signal_file, monkeypatch):
    old = write_signal_file("B-2", _rows([("2026-09-14", 0.1)]), finalThrough="2026-09-07")
    urls = []

    def slow(url, **k):
        urls.append(url)
        if len(urls) == 2:
            raise requests.exceptions.ReadTimeout("모의 시간 초과")
        return _feed([_news_entry()])
    monkeypatch.setattr(ac.feeds, "get_feed", slow)
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "START_D", date(2026, 1, 1))
    r = ac.run_one("B-2")
    assert r["status"] == "failed" and "피드" in r["reason"], r
    assert json.loads((ac.HIST_DIR / "B-2.json").read_text())["data"] == old["data"]


def test_v263_뉴스_목록은_피드_하나가_시간_초과돼도_나머지를_수집(monkeypatch):
    import collect_news_events as cne
    today = date.today()
    good = {"published_parsed": time.struct_time((today.year, today.month, today.day, 0, 0, 0, 0, 1, 0)),
            "title": "Samsung HBM memory supply - Reuters", "summary": "", "link": "https://x"}

    def fake(url, **k):
        if "slow" in url:
            raise requests.exceptions.ReadTimeout("모의 시간 초과")
        return _feed([good])
    monkeypatch.setattr(cne.feeds, "get_feed", fake)
    monkeypatch.setattr(cne.time, "sleep", lambda s: None)
    got = cne.fetch_entries(["https://slow.example/feed", "https://ok.example/feed"])
    assert [e["title"] for e in got] == ["Samsung HBM memory supply"]


def test_v263_신호_피드는_느리지만_성공해도_시간_예산을_넘으면_전체_실패(ac, monkeypatch):
    clock = {"t": 0.0}

    def slow_ok(url, **k):
        clock["t"] += 59.0                                  # 제한(60초) 직전까지 걸리지만 성공하는 피드
        return _feed([_news_entry()])
    monkeypatch.setattr(ac.feeds, "get_feed", slow_ok)
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac.time, "monotonic", lambda: clock["t"])
    with pytest.raises(requests.exceptions.ConnectionError, match="예산"):
        ac._fetch_feeds([f"https://x/{i}" for i in range(13)], "B-2", pause=0)
    assert clock["t"] <= ac.SIGNAL_FEED_BUDGET + 60         # 13개 × 59초(767초)를 다 기다리지 않음


# ───────────── v3.0.1 · 화면 검사 금지어 오탐 — 진짜 값 '-4.54%' 를 옛 허위 정확도로 잡아 10/10·10/13 배포가 막힘 ─────────────
# 돌연변이 시험(mutation_check.py)은 옛 버그를 되살린 복사본 경로를 SIXSENSE_SCREEN_CHECK 로 넘긴다
_SCREEN_CHECK = Path(os.environ.get("SIXSENSE_SCREEN_CHECK")
                     or Path(__file__).resolve().parents[2] / "frontend" / "scripts" / "screen-check.js")
_OLD_FAKE_LINES = ["GBR ★ (1~7w · 4.54%)", "HistGBR (1~7w · 6.86%)", "LSTM ★ (8~21w · 9.19%)"]   # git 6f4a228 의 옛 화면 문구


def _forbidden_list(src: str) -> list[str]:
    body = re.search(r"const forbidden = \[(.*?)\];", src, re.S).group(1)
    return re.findall(r"'([^']*)'", body)


def _number_only(words: list[str]) -> list[str]:
    """숫자·기호만으로 된 금지어 — 매주 바뀌는 진짜 측정값과 우연히 같아지면 오탐이 난다."""
    # 단위가 붙은 숫자(751.1 pt·157억·9배·4.54%p)와 유니코드 마이너스(−)도 숫자만으로 본다
    return [w for w in words if re.fullmatch(r"[\d\s.,%$+\-−/MKBkmb]+(?:pt|p|억|배|원)?", w)]


# 숫자만이어도 진짜 측정값이 될 수 없는 '형식 오류'는 허용 — 이유를 함께 적는다
_NUMBER_ONLY_ALLOWED = {"2026-00": "월이 00 인 날짜 — 측정값으로 나올 수 없는 형식 오류(옛 날짜 표시 버그)"}


def test_v301_화면_검사_금지어에_숫자만으로_된_항목이_없음():
    words = _forbidden_list(_SCREEN_CHECK.read_text())
    assert words, "금지 목록을 못 읽음 — 시험이 헛돎"
    bad = [w for w in _number_only(words) if w not in _NUMBER_ONLY_ALLOWED]
    assert not bad, f"숫자만 금지어는 진짜 값과 충돌함 — 옛 문구의 문맥으로 바꿀 것: {bad}"


def test_v301_옛_허위_정확도_문구는_여전히_막힘():
    words = _forbidden_list(_SCREEN_CHECK.read_text())
    for line in _OLD_FAKE_LINES:
        assert any(w in line for w in words), f"옛 허위 문구가 금지 목록에 안 걸림: {line}"
        # 모델 이름(GBR ★ 등)을 빼고 괄호 부분만 남아도 막혀야 함 — '1~7w'·'8~21w' 문맥이 실제로 일하는지
        tail = line[line.index("("):]
        assert any(w in tail for w in words), f"모델 이름 없이 옛 수치 문구가 통과: {tail}"


def test_v301_숫자만_금지어_검사가_정답을_아는_입력에서_작동():
    assert _number_only(["GBR ★", "4.54%", "4.92M", "1~7w", "−4.54%", "751.1 pt", "157억", "9배", "4.54%p", "8~21w", "B-3 갱신"]) \
        == ["4.54%", "4.92M", "−4.54%", "751.1 pt", "157억", "9배", "4.54%p"]


# ───────────── v3.0.2 · 실제 뉴스가 인용한 'TrendForce' 를 옛 허위 출처 표시로 오인해 배포 차단 (2026-12-07 시험 실행) ─────────────
def _strip_external(text: str, data: dict) -> str:
    """screen-check.js 의 stripExternal 을 node 로 실행 — 브라우저 없이 시험."""
    import subprocess
    js = ("globalThis.window = {}; eval(require('fs').readFileSync(process.argv[1], 'utf8'));"
          "const a = JSON.parse(process.argv[2]); process.stdout.write(JSON.stringify(window.stripExternal(a.text, a.data)));")
    out = subprocess.run(["node", "-e", js, str(_SCREEN_CHECK), json.dumps({"text": text, "data": data})],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:300]
    return json.loads(out.stdout)


def _hits(text: str) -> list[str]:
    return [w for w in _forbidden_list(_SCREEN_CHECK.read_text()) if w in text]


_NEWS_DATA = {"news": [{"title": "D램 가격 상승 — TrendForce 보고서", "titleEn": "DRAM prices rise, TrendForce says",
                        "source": "TrendForce", "summary": "조사기관 TrendForce 에 따르면 공급과잉 우려가 줄었다"}],
              "events": [{"title": "수출 규제", "summary": "S&P Global 분석", "effects": [{"text": "Polymarket 확률 하락"}]}]}


def test_v302_실제_뉴스가_인용한_이름은_금지어_검사에서_빠짐():
    page = ("뉴스 · D램 가격 상승 — TrendForce 보고서 · DRAM prices rise, TrendForce says · TrendForce · "
            "조사기관 TrendForce 에 따르면 공급과잉 우려가 줄었다 · 이벤트 · 수출 규제 · S&P Global 분석 · Polymarket 확률 하락")
    assert _hits(page), "전제: 지우기 전엔 금지어가 걸려야 함"
    assert _hits(_strip_external(page, _NEWS_DATA)) == []


def _fake_source_hits(data: dict) -> list[str]:
    import subprocess
    js = ("globalThis.window = {}; eval(require('fs').readFileSync(process.argv[1], 'utf8'));"
          "process.stdout.write(JSON.stringify(window.fakeSourceHits(JSON.parse(process.argv[2]))));")
    out = subprocess.run(["node", "-e", js, str(_SCREEN_CHECK), json.dumps(data)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:300]
    return json.loads(out.stdout)


def test_v302_옛_허위_출처_표시는_신호_데이터에서_여전히_막힘():
    bad = {"signalsB": [{"id": "B-6", "source": "TrendForce"}], "signalsA": [{"id": "A-1", "source": "Yahoo Finance"}],
           "macro": [{"id": "cu", "source": "LME Public"}], "news": _NEWS_DATA["news"]}
    assert _fake_source_hits(bad) == ["B-6: TrendForce", "cu: LME Public"]
    assert _fake_source_hits({"signalsA": [{"id": "A-1", "source": "Yahoo Finance"}], "news": _NEWS_DATA["news"]}) == []


def test_v302_화면_코드에_옛_허위_출처_이름을_직접_쓰지_않음():
    names = re.search(r"window\.FAKE_SOURCES = \[(.*?)\];", _SCREEN_CHECK.read_text(), re.S).group(1)
    names = re.findall(r"'([^']*)'", names)
    assert "TrendForce" in names, "목록을 못 읽음 — 시험이 헛돎"
    screens = Path(__file__).resolve().parents[2] / "frontend" / "src" / "screens"
    hits = [f"{f.name}: {n}" for f in screens.glob("*.jsx") for n in names if re.search(rf"\b{re.escape(n)}\b", f.read_text())]
    assert not hits, hits


def test_v302_뉴스를_지운_뒤에도_우리_화면의_금지_문구는_잡힘():
    """보호 유지 — 뉴스·이벤트 글자를 지워도, 우리 화면이 만든 옛 허위 문구('현재 계약가'·'GBR ★')는 그대로 남아 걸려야 한다."""
    page = "현재 계약가 · GBR ★ (1~7w · 4.54%) · D램 가격 상승 — TrendForce 보고서 · 조사기관 TrendForce 에 따르면 공급과잉 우려가 줄었다"
    hits = _hits(_strip_external(page, _NEWS_DATA))
    assert "현재 계약가" in hits and "GBR ★" in hits and "1~7w" in hits, hits


def test_v302_수집_현황_화면의_출처도_검사됨():
    """S-014 수집 현황은 collection.groupA/groupB 의 출처를 보여 준다 — 신호 카드에 없는 A-2·B-2·B-3·B-4 도 여기서 보인다."""
    data = {"collection": {"groupA": [{"id": "A-2", "source": "S&P Global"}], "groupB": [{"id": "B-4", "source": "GPR Index"}]}}
    assert _fake_source_hits(data) == ["A-2: S&P Global"]


# ───────────── v3.1 · A-5 제외 — 데이터 출처 AWS 계정이 무료 플랜 종료로 닫힘 (2026-11-17~, 사용자 결정 2026-12-08) ─────────────
def test_v31_A5는_화면_검증_요약에서_제외되고_사유가_있음():
    import build_frontend_data as bfd
    reason = bfd.INVALID_SIGNALS.get("A-5", "")
    assert "AWS" in reason and "종료" in reason, reason
    assert "A-5" in bfd.invalid_signals()          # 화면·AI 요약·예측 검증이 모두 이 함수를 쓴다


def test_v31_A5_수집과_AWS_의존이_정리됨(ac):
    assert "A-5" not in ac.COLLECTORS
    repo = Path(__file__).resolve().parents[2]
    assert "boto3" not in (repo / "backend/requirements.txt").read_text()
    assert "AWS_" not in (repo / ".github/workflows/refresh.yml").read_text()


def test_v31_A5_옛_기록은_지우지_않음():
    repo = Path(__file__).resolve().parents[2]
    rows = json.loads((repo / "backend/data/historical/A-5.json").read_text())["data"]
    assert len(rows) >= 22 and rows[-1]["week"] == "2026-11-16", (len(rows), rows[-1])


# ───────────── v3.2 · 구글 뉴스가 미국 서버 요청을 거부 — 뉴스 111건·이벤트 0건으로 조용히 줄고 신호 4개 실패 (2026-12-08) ─────────────
def _resp(status, headers=None, entries=None):
    obj = _feed(entries or [], status=status)
    obj.headers = headers or {}
    return obj


def test_v32_요청_과다_거부면_잠깐_기다렸다_한_번_다시_시도(monkeypatch):
    import feeds
    seq, waits = [_resp(429), _resp(200, entries=[_news_entry()])], []
    monkeypatch.setattr(feeds, "_get_once", lambda url, **k: seq.pop(0))
    monkeypatch.setattr(feeds.time, "sleep", lambda s: waits.append(s))
    f = feeds.get_feed("https://news.google.com/rss/search?q=x")
    assert f.get("status") == 200 and waits == [feeds.RETRY_WAIT_DEFAULT] and not seq


def test_v32_서버가_알려준_대기_시간도_상한을_넘지_않음(monkeypatch):
    import feeds
    seq, waits = [_resp(503, {"retry-after": "600"}), _resp(503)], []
    monkeypatch.setattr(feeds, "_get_once", lambda url, **k: seq.pop(0))
    monkeypatch.setattr(feeds.time, "sleep", lambda s: waits.append(s))
    f = feeds.get_feed("https://example.com/feed")
    assert f.get("status") == 503 and waits == [feeds.RETRY_WAIT_MAX]      # 다시 시도는 1번뿐, 그래도 거부면 그대로 돌려줌


def test_v32_구글_뉴스끼리는_요청_간격을_둔다():
    import feeds
    assert feeds.pause_for("https://news.google.com/rss/search?q=x", 0.2) >= 1.0
    assert feeds.pause_for("https://technews.tw/feed/", 0.2) == 0.2


def test_v32_신호_피드_실패_문구는_이유가_먼저(ac, monkeypatch):
    monkeypatch.setattr(ac.feeds, "get_feed", lambda url, **k: _feed([], status=429))
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    with pytest.raises(requests.exceptions.ConnectionError) as e:
        ac._fetch_feeds(["https://news.google.com/rss/search?q=" + "x" * 80], "B-2", pause=0)
    msg = str(e.value)
    assert "429" in msg[:60], msg                   # 출력이 잘려도 이유는 보이게


def test_v32_뉴스_목록은_거부된_피드를_응답_코드별로_기록(monkeypatch, capsys):
    import collect_news_events as cne
    today = date.today()
    ok = {"published_parsed": time.struct_time((today.year, today.month, today.day, 0, 0, 0, 0, 1, 0)),
          "title": "Samsung HBM memory supply - Reuters", "summary": "", "link": "https://x"}
    monkeypatch.setattr(cne.feeds, "get_feed", lambda url, **k: _feed([], status=429) if "bad" in url else _feed([ok]))
    monkeypatch.setattr(cne.time, "sleep", lambda s: None)
    got = cne.fetch_entries(["https://bad.example/1", "https://bad.example/2", "https://ok.example/1"])
    out = capsys.readouterr().out
    assert len(got) == 1 and "3개 중" in out and "429×2" in out, out


# ───────────── v3.2 · 정기 실행이 2주 연속 실패했는데 아무도 몰랐음 (2026-11-24·12-01) → 화면에 "N일째 갱신 안 됨" 경고 ─────────────
# 돌연변이 시험이 옛 버그를 되살린 복사본 경로를 SIXSENSE_STALENESS 로 넘긴다
_STALENESS = Path(os.environ.get("SIXSENSE_STALENESS")
                  or Path(__file__).resolve().parents[2] / "frontend" / "src" / "utils" / "staleness.js")


def _stale_info(updated_at, now_iso):
    import subprocess
    js = ("import(process.argv[1]).then(m => process.stdout.write(JSON.stringify("
          "m.staleInfo(process.argv[2] === 'null' ? null : process.argv[2], Date.parse(process.argv[3])))))")
    out = subprocess.run(["node", "-e", js, _STALENESS.as_uri(), str(updated_at), now_iso],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:300]
    return json.loads(out.stdout)


def test_v32_갱신_후_8일까지는_경고_없음_8일이_지나면_경고():
    assert _stale_info("2026-12-08T01:01:00Z", "2026-12-15T01:00:00Z") == {"stale": False, "days": 6}
    assert _stale_info("2026-12-08T01:01:00Z", "2026-12-16T01:00:00Z") == {"stale": False, "days": 7}   # 8일 직전
    assert _stale_info("2026-12-08T01:01:00Z", "2026-12-16T02:00:00Z") == {"stale": True, "days": 8}    # 8일 + 1시간
    assert _stale_info("2026-12-08T01:01:00Z", "2026-12-17T02:00:00Z") == {"stale": True, "days": 9}


def test_v32_생성_시각이_없으면_경고():
    assert _stale_info(None, "2026-12-08T00:00:00Z")["stale"] is True


def test_v32_화면_데이터에_기계용_생성_시각이_있음():
    from data_checks import check_frontend_data
    # 실제 화면 데이터 위치를 직접 지정 — 돌연변이 시험은 코드만 복사하므로, 코드 기준 위치에는 이 파일이 없어 '항상 실패'했다 (v3.2.2)
    problems = check_frontend_data(Path(__file__).resolve().parents[2] / "frontend" / "src" / "mocks" / "data.js")
    assert not [p for p in problems if "updatedAt" in p], problems


def test_v32_대기_시간을_날짜_형식으로_알려줘도_해석(monkeypatch):
    import feeds
    from email.utils import format_datetime
    from datetime import timedelta as _td
    now = datetime(2026, 12, 8, 2, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(feeds, "_utcnow", lambda: now)
    assert feeds._retry_wait({"headers": {"retry-after": format_datetime(now + _td(seconds=7), usegmt=True)}}) == 7
    assert feeds._retry_wait({"headers": {"retry-after": format_datetime(now + _td(hours=1), usegmt=True)}}) == feeds.RETRY_WAIT_MAX
    assert feeds._retry_wait({"headers": {"retry-after": "아무말"}}) == feeds.RETRY_WAIT_DEFAULT


def test_v32_남은_시간_예산이_모자라면_다시_시도하지_않음(monkeypatch):
    import feeds
    seq, waits = [_resp(429), _resp(200)], []
    monkeypatch.setattr(feeds, "_get_once", lambda url, **k: seq.pop(0))
    monkeypatch.setattr(feeds.time, "sleep", lambda s: waits.append(s))
    monkeypatch.setattr(feeds.time, "monotonic", lambda: 1000.0)
    f = feeds.get_feed("https://news.google.com/rss/search?q=x", deadline=1000.0 + 30)   # 대기 20초 + 받기 60초 > 30초
    assert f.get("status") == 429 and waits == [] and len(seq) == 1


def test_v32_뉴스_목록은_내용이_깨진_정상_응답도_실패로_셈(monkeypatch, capsys):
    import collect_news_events as cne
    monkeypatch.setattr(cne.feeds, "get_feed", lambda url, **k: _feed([], status=200, bozo=True))
    monkeypatch.setattr(cne.time, "sleep", lambda s: None)
    cne.fetch_entries(["https://x.example/1"])
    assert "읽기 실패×1" in capsys.readouterr().out


# ───────────── v3.2.1 · 화면 이벤트가 전부 '[모니터링]' 자리 채움 문구 (2026-12-07·12-08 실행) ─────────────
# AI 이벤트 10건이 기사 번호 연결에서 모두 버려졌는데, 분류별 자리 채움 때문에 결과가 0건이 아니어서
# v2.6 의 'AI 결과를 못 쓰면 키워드 방식으로 대체' 장치가 작동하지 않았다. 화면에는 "관련 헤드라인 미수집"(사실과 다름).
_EV_TYPES = ["국내 반도체", "물리적 충돌", "금융 위기", "기타", "물리적 충돌"]


def _ev_pool(n=30):
    return [{"date": "2026-12-01", "source": "Reuters", "title": f"Missile strike near port {i}",
             "summary": f"Military tension rises {i}", "link": f"https://x.example/{i}"} for i in range(n)]


def _ev_items(idxs):
    return [{"idx": v, "title_ko": f"한국어 제목 {k}", "summary_ko": "한국어 요약입니다.", "tone": "neg",
             "type": _EV_TYPES[k % len(_EV_TYPES)]} for k, v in enumerate(idxs)]


def test_v321_AI_이벤트_번호가_모두_틀리면_자리채움_대신_실제_기사(capsys):
    import collect_news_events as cne
    events, method = cne.choose_events(_ev_items(range(31, 41)), _ev_pool())
    assert cne.real_events(events) >= 1, [e["title"] for e in events]
    assert "키워드" in method and "Gemini" not in method.split("(")[0]
    out = capsys.readouterr().out
    assert "연결하지 못함" in out and "31" in out          # 버린 번호가 기록에 남아야 다음에 원인을 확정할 수 있다


def test_v321_번호_일부만_틀리면_나머지는_AI_결과_그대로(capsys):
    import collect_news_events as cne
    events, method = cne.choose_events(_ev_items([1, 2, 3, 4, 5, 6, 7, 99, 98, 97]), _ev_pool())
    assert method.startswith("Gemini LLM 분류")
    assert sum(e["title"].startswith("한국어 제목") for e in events) == 7     # AI 결과 7건은 그대로
    assert "번호 해석 실패 3건" in capsys.readouterr().out


def test_v321_모자란_자리는_실제_기사로_먼저_채우고_같은_문구를_반복하지_않음():
    """12/8 실행: AI 가 이벤트 5건(모두 '기타')만 줌 → 자리 채움 5건(같은 문구 2건 중복)이 실제 기사 4건과 섞임.
    사용자 결정: 빈 자리는 AI 가 고르지 않은 실제 후보 기사(키워드 분류)로 먼저 채우고, 정말 후보가 없는 분류만 자리 채움 1건."""
    import collect_news_events as cne
    items = [dict(it, type="기타") for it in _ev_items([1, 2, 3, 4, 5])]
    events, method = cne.choose_events(items, _ev_pool())         # 후보는 모두 '물리적 충돌' 성격(미사일·군사)
    titles = [e["title"] for e in events]
    assert len(titles) == len(set(titles)), titles                 # 같은 문구 반복 없음
    ph = [e for e in events if e.get("placeholder")]
    assert {e["type"] for e in ph} == {"국내 반도체", "금융 위기"}   # 후보가 없는 분류만 (날씨는 화면 제외라 자리 채움도 없음)
    assert any(e["type"] == "물리적 충돌" and not e.get("placeholder") for e in events)   # 빈 분류를 실제 기사로
    assert "키워드 보충" in method


def test_v321_자리채움은_표시가_있고_미수집이라고_쓰지_않음():
    import collect_news_events as cne
    p = cne._make_placeholder("기타", "2026-12-01")
    assert p["placeholder"] is True and "미수집" not in p["summary"]


def test_v321_후보가_없으면_실제_이벤트_0건():
    import collect_news_events as cne
    events, _ = cne.choose_events([], [])
    assert cne.real_events(events) == 0                   # → main 은 기존 이벤트 파일을 유지한다


def test_v321_같은_번호를_두_번_주면_범위_밖과_구분해_기록(capsys):
    """12/8 재실행: 번호 13·24 가 '번호 해석 실패'로 기록됐지만 실제로는 같은 번호 중복이었다 — 원인 확정용 기록이 틀리면 안 됨."""
    import collect_news_events as cne
    events, _ = cne.choose_events(_ev_items([1, 2, 3, 3, 40]), _ev_pool())
    out = capsys.readouterr().out
    assert "번호 해석 실패 1건" in out and "'40'" in out
    assert "같은 번호 중복 1건" in out and "'3'" in out


def _front_js(tmp_path, events):
    d = {"meta": {"updatedAt": "2026-12-08T05:24:04Z"}, "news": [{"title": "뉴스"}], "events": events}
    f = tmp_path / "data.js"
    f.write_text("export const SIXSENSE_DATA = " + json.dumps(d, ensure_ascii=False) + ";\n")
    return f


def test_v321_데이터_검사_이벤트가_자리채움뿐이면_문제(tmp_path):
    from data_checks import check_frontend_data
    ph = [{"title": "[모니터링] 중동 군사 긴장 추적", "placeholder": True},
          {"title": "[모니터링] Fed 금리 정책 추적"}]                 # 표시가 없던 옛 데이터도 제목으로 잡는다
    assert [p for p in check_frontend_data(_front_js(tmp_path, ph)) if "자리 채움" in p]
    ok = ph + [{"title": "미 의회, 대중국 블랙웰 칩 판매 금지 추진"}]
    assert not [p for p in check_frontend_data(_front_js(tmp_path, ok)) if "자리 채움" in p]


def test_v321_AI_이벤트가_모두_날씨면_날씨를_먼저_빼고_실제_기사로(capsys):
    """12/7 08:22·12/8 03:25 실행: AI 이벤트가 모두 '기상이변' → 분류 맞추기 뒤에 날씨를 빼는 규칙 때문에 자리 채움 4건만 남음.
    (독립 검토가 git 기록의 ev-1·2·4·5 패턴으로 찾아냄 — 처음엔 '번호 연결 실패'로 잘못 단정)"""
    import collect_news_events as cne
    items = [dict(it, type="기상이변") for it in _ev_items(range(1, 11))]
    events, method = cne.choose_events(items, _ev_pool())
    assert not [e for e in events if e["type"] == "기상이변"]          # 날씨는 분류 맞추기 전에 빠져야 함
    assert cne.real_events(events) >= 5 and method == "키워드 휴리스틱"
    assert "날씨" in capsys.readouterr().out


def test_v321_키워드_보충_건수는_화면에_남은_예비_기사_수():
    import collect_news_events as cne
    items = _ev_items([1, 2, 3]) + [dict(it, type="기상이변") for it in _ev_items([4, 5, 6, 7])]
    events, method = cne.choose_events(items, _ev_pool())
    assert not [e for e in events if e["type"] == "기상이변"]          # 날씨는 화면에 남지 않으므로 세지도 않는다
    n_spare = cne.real_events(events) - sum(e["title"].startswith("한국어 제목") for e in events)
    assert method == f"Gemini LLM 분류 + 키워드 보충 {n_spare}건" and n_spare > 0


def test_v321_뉴스도_같은_번호를_두_번_주면_한_번만(capsys):
    import collect_news_events as cne
    news = cne.merge_news_only(_ev_items([3, 3, 4]), _ev_pool())
    assert len(news) == len({n["link"] for n in news}) == 2
    assert "같은 번호 중복 1건" in capsys.readouterr().out


def test_v321_실제_이벤트가_0건이면_기존_파일을_덮어쓰지_않음(tmp_path):
    import collect_news_events as cne
    f = tmp_path / "events.json"
    f.write_text('{"events": ["옛 실제 기사"]}')
    ph = [cne._make_placeholder("기타", "2026-12-01")]
    assert cne.save_events({"events": ph}, ph, f) is False and "옛 실제 기사" in f.read_text()
    real = [{"title": "미 의회, 블랙웰 칩 판매 금지 추진"}]
    assert cne.save_events({"events": real}, real, f) is True and "블랙웰" in f.read_text()


@pytest.mark.parametrize("text,exp", [
    ("삼성전자 투자 규모 10조 원 확대", "기타"), ("Fed rate hike magnitude surprises markets", "금융 위기"),
    ("규모 6.5 지진 발생", "기상이변"), ("Magnitude 7.1 earthquake hits Taiwan", "기상이변"), ("대만 규모7 강진", "기상이변"), ("반도체 투자 규모 5조 원", "기타")])
def test_v321_키워드_분류기가_규모를_무조건_지진으로_보지_않음(text, exp):
    """재검토에서 재현: '규모'·'magnitude' 글자만 있으면 날씨로 분류 → 경제 기사가 날씨로 빠질 수 있음(12/7·12/8 원인 후보)."""
    import collect_news_events as cne
    assert cne.classify_category(text)[0] == exp


def test_v321_날씨_기록은_AI_분류와_키워드_재분류를_구분(capsys):
    import collect_news_events as cne
    items = [dict(it, type="기상이변") for it in _ev_items([1, 2])] + [dict(it, type="??") for it in _ev_items([3])]
    pool = _ev_pool()
    pool[2] = dict(pool[2], title="Magnitude 7.1 earthquake hits Taiwan", summary="quake")
    cne.choose_events(items, pool)
    out = capsys.readouterr().out
    assert "AI 분류 2건" in out and "키워드 재분류 1건" in out


# ───────────── v3.2.2 · 큰 지진이 난 주에 AI 에 보내는 후보 30건 중 26건이 날씨 → 화면 이벤트가 자리 채움으로 남은 사고 (12/8·12/22) ─────────────
def _cand(title, day=None):
    return {"title": title, "summary": "", "date": day or date.today().isoformat(), "source": "시험", "link": ""}


def _quake_week():
    quakes = [_cand(f"Powerful earthquake of magnitude 7.2 strikes Japan; tsunami warning issued #{i}") for i in range(200)]
    return quakes + (
        [_cand(f"삼성전자 노조 협상 결렬 #{i}") for i in range(3)]
        + [_cand(f"Israel Iran war missile strike ceasefire terror #{i}") for i in range(40)]
        + [_cand(f"Fed rate hike inflation crude oil surge #{i}") for i in range(40)]
        + [_cand(f"Netherlands lawmakers debate chip bill #{i}") for i in range(5)])


def _cats(cne, entries):
    out = {}
    for e in entries:
        c = cne.classify_category(e["title"] + " " + e["summary"])[0]
        out[c] = out.get(c, 0) + 1
    return out


def test_v322_지진이_많은_주에도_후보에_날씨가_없고_네_분류가_모두_있음(capsys):
    import collect_news_events as cne
    got = cne.pick_event_candidates(_quake_week())
    cats = _cats(cne, got)
    assert len(got) == 30 and "기상이변" not in cats
    # 적은 분류는 있는 만큼 모두, 남는 몫은 나머지 두 분류가 고르게
    assert cats == {"국내 반도체": 3, "기타": 5, "물리적 충돌": 11, "금융 위기": 11}
    assert "날씨 200건 제외" in capsys.readouterr().out


@pytest.mark.parametrize("entries, n", [
    ([], 0),
    ([_cand(f"earthquake tsunami #{i}") for i in range(50)], 0),                      # 전부 날씨
    ([_cand(f"Fed rate hike inflation #{i}") for i in range(50)], 30),                # 한 분류뿐
    ([_cand("삼성전자 파업"), _cand("Fed rate hike"), _cand("earthquake")], 2),         # 30건 미만
])
def test_v322_후보가_치우치거나_모자라도_있는_만큼_중복_없이(entries, n):
    import collect_news_events as cne
    got = cne.pick_event_candidates(entries)
    assert len(got) == n and len({e["title"] for e in got}) == n


def test_v322_분류_안에서는_점수가_높은_기사가_먼저():
    import collect_news_events as cne
    old = _cand("Fed rate hike", "2020-01-01")
    new = _cand("Fed rate hike inflation crude oil surge war")
    assert cne.pick_event_candidates([old, new], limit=1) == [new]


def test_v322_main이_AI에_보내는_이벤트_후보에_날씨가_없음(monkeypatch):
    import collect_news_events as cne
    class Stop(Exception):
        pass
    sent = {}

    def fake_llm(news, events):
        sent["events"] = events
        raise Stop
    pools = iter([[_cand("DRAM price news")], _quake_week()])
    monkeypatch.setattr(cne, "fetch_entries", lambda urls: next(pools))
    monkeypatch.setattr(cne, "llm_enrich_split", fake_llm)
    with pytest.raises(Stop):
        cne.main()
    cats = _cats(cne, sent["events"])
    assert "기상이변" not in cats and set(cats) == set(cne.SHOWN_EVENT_CATS)


# ───────────── v3.2.2 · 관세청(A-3) 수집이 3회 연속 실패했는데 화면은 '정상 12 · 실패 0' 이던 사고 (12/8~12/22) ─────────────
@pytest.fixture
def status_file(ac):
    return ac.STATUS_FILE          # conftest 가 임시 폴더로 바꿔 둔다


def _collection(monkeypatch, tmp_path, status, collected="2026-12-08", ref="2026-12-22", invalid=None, rows=None):
    import build_frontend_data as bfd
    f = tmp_path / "status.json"
    if status is not None:
        f.write_text(json.dumps({"signals": status}))
    monkeypatch.setattr(bfd, "COLLECT_STATUS", f, raising=False)
    monkeypatch.setattr(bfd, "invalid_signals", lambda: invalid or {})
    rows = [{"week": "2026-11-30", "value": 1.0}, {"week": "2026-12-07", "value": 2.0}] if rows is None else rows
    monkeypatch.setattr(bfd, "load_signal", lambda sid: {"data": rows, "collectedAt": collected, "source": "시험"})
    return {r["id"]: r for r in bfd.build_collection("A", ref)}


FAILED_A3 = {"A-3": {"ok": False, "at": "2026-12-22T02:35:00Z", "reason": "관세청 연결 실패 5개월", "failStreak": 3}}


def test_v322_이번에_실패한_신호는_정상이_아니라_이전_값_사용으로_표시(monkeypatch, tmp_path):
    rows = _collection(monkeypatch, tmp_path, FAILED_A3)
    assert rows["A-3"]["status"] == "kept" and rows["A-1"]["status"] == "ok"
    why = rows["A-3"]["reason"]
    assert "연속 3회" in why and "2026-12-08" in why and "관세청 연결 실패 5개월" in why


@pytest.mark.parametrize("status, kw, expected", [
    (None, {}, "ok"),                                                                        # 기록 파일 없음 → 기존 판정
    ({"A-3": {"ok": True, "at": "2026-12-22T02:35:00Z", "failStreak": 0}}, {}, "ok"),          # 다시 성공
    (FAILED_A3, {"ref": "2026-12-23"}, "stale"),                                             # 14일 초과
    (FAILED_A3, {"invalid": {"A-3": "값 이상"}}, "invalid"),                                   # 제외가 우선
    (FAILED_A3, {"rows": []}, "fail"),                                                       # 쓸 값이 아예 없음
])
def test_v322_수집_상태_우선순위(monkeypatch, tmp_path, status, kw, expected):
    assert _collection(monkeypatch, tmp_path, status, **kw)["A-3"]["status"] == expected


def test_v322_깨진_기록_파일이_있어도_화면_데이터는_만들어짐(monkeypatch, tmp_path):
    import build_frontend_data as bfd
    f = tmp_path / "status.json"
    monkeypatch.setattr(bfd, "COLLECT_STATUS", f)
    for broken in ("{깨짐", "[]", '{"signals": []}', '{"signals": {"A-3": "x"}}'):
        f.write_text(broken)
        assert bfd.failed_signals() == {}


def test_v322_신호_14개_밖의_실패도_목록에_나옴(monkeypatch, tmp_path):
    import build_frontend_data as bfd
    f = tmp_path / "status.json"
    f.write_text(json.dumps({"signals": {**FAILED_A3, "target-dram": {"ok": False, "reason": "주가 수집 실패", "failStreak": 1},
                                         "macro-fed": {"ok": True, "failStreak": 0}}}))
    monkeypatch.setattr(bfd, "COLLECT_STATUS", f)
    other = bfd.other_failed()
    assert [o["id"] for o in other] == ["target-dram"] and other[0]["name"] == "메모리 3사 주가지수"


def test_v322_수집_결과_기록_연속_실패와_한_신호만_실행(ac, status_file, monkeypatch):
    results = {"A-3": {"signalId": "A-3", "status": "failed", "reason": "끊김"}, "A-1": {"signalId": "A-1", "status": "ok", "weeks": 1, "source": "s"}}
    monkeypatch.setattr(ac, "COLLECTORS", {"A-3": None, "A-1": None})
    monkeypatch.setattr(ac, "run_one", lambda sid: results[sid])

    def run(*args):
        monkeypatch.setattr("sys.argv", ["auto_collectors.py", *args])
        ac.main()
        return json.loads(status_file.read_text())["signals"]
    run("--all")
    got = run("--all")
    assert got["A-3"]["ok"] is False and got["A-3"]["failStreak"] == 2 and got["A-1"]["ok"] is True
    before = got["A-1"]
    results["A-3"] = {"signalId": "A-3", "status": "ok", "weeks": 1, "source": "s"}
    got = run("A-3")
    assert got["A-3"]["ok"] is True and got["A-3"]["failStreak"] == 0 and got["A-1"] == before


def test_v322_공개되는_기록에_키나_주소가_남지_않음(ac, status_file, monkeypatch):
    monkeypatch.setenv("KCS_API_KEY", "abc+SECRET/key==")
    for reason in (
        "HTTPSConnectionPool(host='apis.data.go.kr', port=443): Max retries exceeded with url: /1220000/x?serviceKey=abc%2BSECRET%2Fkey%3D%3D&strtYymm=202612",
        "401 Client Error for url: https://apis.data.go.kr/x?serviceKey=abc%2BSECRET%2Fkey%3D%3D",
        "키 오류: abc+SECRET/key== 는 잘못된 키",
        "키 오류: abc%2BSECRET%2Fkey%3D%3D",
    ):
        ac.record_result({"signalId": "A-3", "status": "failed", "reason": reason})
        text = status_file.read_text()
        assert "SECRET" not in text and "serviceKey" not in text and "http" not in text.lower().replace("httpsconnectionpool", ""), text


def test_v322_데이터_검사가_이전_값_사용_상태를_정상으로_인정(tmp_path):
    from data_checks import check_frontend_data
    f = tmp_path / "data.js"
    d = {"collection": {"groupA": [{"id": "A-3", "status": "kept"}, {"id": "A-1", "status": "이상한값"}]}}
    f.write_text(f"export const SIXSENSE_DATA = {json.dumps(d, ensure_ascii=False)};\n")
    hits = [p for p in check_frontend_data(f) if "수집 상태" in p]
    assert len(hits) == 1 and "A-1" in hits[0]


# ───────────── v3.2.2 · A-3 이 디램만 담고 있는데 '메모리 수출(HS 854232)'로 표시된 사고 (2026-12-24 발견) ─────────────
_KCS_ROWS = [("8542321030", "플래시 메모리", "3140296286"), ("8542321010", "디램", "21802446026"),
             ("8542323000", "복합구조칩 집적회로", "13973376691"), ("-", "-", "40307322034")]   # 2026-11 실제 값, 순서만 바꿈


def _kcs_response(rows, xml):
    items = [{"hsCode": h, "statKor": n, "expDlr": v} for h, n, v in rows]
    r = FakeResponse({"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": items} if items else ""}}})
    if xml:   # 실제 관세청 응답은 XML
        r.text = "<response><header><resultCode>00</resultCode></header><body><items>" + "".join(
            "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in i.items()) + "</item>" for i in items) + "</items></body></response>"

        def not_json():
            raise ValueError("JSON 아님")
        r.json = not_json
    return r


@pytest.mark.parametrize("xml", [True, False])
def test_v322_A3_줄_순서가_바뀌어도_디램만_고름(ac, monkeypatch, xml):
    monkeypatch.setenv("KCS_API_KEY", "test")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac.requests, "get", lambda *a, **k: _kcs_response(_KCS_ROWS, xml))
    data, _, source = ac.collect_A3_kcs()
    assert {r["value"] for r in data} == {21802446026.0}
    assert "디램" in source and "8542321010" in source and "메모리" not in source


@pytest.mark.parametrize("xml", [True, False])
def test_v322_A3_응답에_디램이_없으면_저장하지_않음(ac, monkeypatch, xml):
    monkeypatch.setenv("KCS_API_KEY", "test")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac.requests, "get", lambda *a, **k: _kcs_response([r for r in _KCS_ROWS if r[1] != "디램"], xml))
    r = ac.run_one("A-3")
    assert r["status"] == "failed" and "디램" in r["reason"]
    assert not (ac.HIST_DIR / "A-3.json").exists()


def test_v322_A3_아직_발표되지_않은_달은_건너뜀(ac, monkeypatch):
    monkeypatch.setenv("KCS_API_KEY", "test")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "END_D", date(2026, 12, 24))
    monkeypatch.setattr(ac.requests, "get", lambda url, params=None, timeout=None:
                        _kcs_response([] if params["strtYymm"] == "202612" else _KCS_ROWS, True))
    assert ac.run_one("A-3")["status"] == "ok"


def test_v322_A3_이름과_데이터_검사가_디램_기준(tmp_path):
    from build_frontend_data import SIGNAL_META
    from data_checks import RULES
    meta = SIGNAL_META["A-3"]
    assert "디램" in meta["name"] and "메모리" not in meta["name"] and "8542321010" in meta["desc"]
    old_source = "관세청 data.go.kr Itemtrade HS 854232 (메모리) 월간 수출 (18개월, USD)"
    assert not all(w in old_source for w in RULES["A-3"]["words"])      # 옛 이름의 자료는 검사에 걸려야 함


# ───────────── v3.2.2 · AI 가 작동했는데 키워드로 보충한 이벤트에 'LLM 비활성'이라고 표시된 사고 (2026-12-24 사이트) ─────────────
def test_v322_키워드로_만든_항목은_AI가_꺼졌다고_말하지_않음():
    import collect_news_events as c
    pool = [{"title": t, "summary": "", "date": "2026-12-20", "source": "s", "link": ""} for t in
            ("삼성전자 파업 성과급 갈등", "우크라이나 미사일 공습", "연준 금리 인상", "이스라엘 공습", "일본 규모 6.5 지진", "새로운 소식")]
    text = json.dumps([c._keyword_events(pool), c.heuristic_news_only(pool), c.heuristic_fallback(pool)], ensure_ascii=False)
    assert "비활성" not in text and "휴리스틱" not in text      # 사실과 다르고 어려운 말
    assert all("키워드 자동 분류" in e["summary"] for e in c._keyword_events(pool))   # AI 요약이 아님은 계속 밝힘


# ───────────── v3.2.2 독립 검토 · 관세청 오류 응답(HTTP 200)을 '미발표 달'로 보고 건너뛰어 틀린 값을 정상으로 저장 ─────────────
_LIMIT = "<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR</returnAuthMsg></cmmMsgHeader></OpenAPI_ServiceResponse>"


def _text_response(text):
    r = _kcs_response([], True)
    r.text = text
    return r


_EMPTY_OK = "<response><header><resultCode>00</resultCode></header><body><items/></body></response>"
_BAD = [
    _LIMIT, "<response><header><resultCode>99</resultCode></header><body><items/></body></response>",
    "<html><body>점검 중<br></body></html>", "<response><header>", ""]


@pytest.mark.parametrize("month, bad", [(m, b) for m in ("202609", "202611") for b in _BAD] + [("202609", _EMPTY_OK)])   # 중간 달만 빈 경우
def test_v322_A3_오류_응답이면_달을_건너뛰지_않고_전체_실패(ac, monkeypatch, bad, month):
    monkeypatch.setenv("KCS_API_KEY", "test")
    monkeypatch.setattr(ac.time, "sleep", lambda s: None)
    monkeypatch.setattr(ac, "END_D", date(2026, 11, 30))
    monkeypatch.setattr(ac.requests, "get", lambda url, params=None, timeout=None:
                        _text_response(bad) if params["strtYymm"] == month else _kcs_response(_KCS_ROWS, True))
    r = ac.run_one("A-3")
    assert r["status"] == "failed" and "관세청" in r["reason"], r
    assert not (ac.HIST_DIR / "A-3.json").exists()


def test_v322_공개되는_실행_기록에도_키가_찍히지_않음(ac, monkeypatch, capsys):
    monkeypatch.setenv("KOSIS_API_KEY", "FAKEkosisZmFrZQ=")
    msg = "500 Server Error for url: https://kosis.kr/x.do?method=getList&apiKey=FAKEkosisZmFrZQ%3D&format=json"
    monkeypatch.setattr("sys.argv", ["auto_collectors.py", "A-4"])
    for status in ("failed", "needs_setup"):
        monkeypatch.setattr(ac, "run_one", lambda sid, s=status: {"signalId": sid, "status": s, "reason": msg})
        ac.main()
    out = capsys.readouterr().out
    assert "FAKEkosis" not in out and "500 Server Error" in out


def test_v322_수집에_실패한_신호를_원천_탓으로_표시하지_않음(monkeypatch, tmp_path):
    rows = [{"week": (date(2026, 8, 3) + timedelta(weeks=i)).isoformat(), "value": 1.0} for i in range(20)]
    bad = _collection(monkeypatch, tmp_path, FAILED_A3, collected="2026-12-15", rows=rows)["A-3"]
    assert bad["status"] == "stale" and "20주째 같음" in bad["reason"]
    assert "관세청 연결 실패 5개월" in bad["reason"] and "수집은 되지만" not in bad["reason"] and "원천" not in bad["reason"]
    good = _collection(monkeypatch, tmp_path, {}, collected="2026-12-15", rows=rows)["A-3"]
    assert "수집은 되지만" in good["reason"]
