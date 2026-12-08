"""뉴스 피드 받기 — 대기 시간 제한 (v2.6.3)

feedparser.parse(주소) 는 대기 시간 제한이 없어, 응답 없는 피드 하나가 주간 작업(한도 30분) 전체를 붙잡을 수 있었다.
여기서는 받기 전체(주소 조회·연결·주소 이동·본문)를 별도 작업 줄에서 하고 바깥에서 TOTAL_TIMEOUT 초만 기다린다.
받는 도중에 시간을 재는 방식은 쓰지 않는다 — 조금씩 느리게 오는 응답에서는 받는 도구가 조각이 찰 때까지 기다려
시간 검사가 실행되지 않았다(재현: 제한 2초에 20초 걸림).
(2026-09-27 실측: 피드 49개의 기사 제목이 기존 feedparser.parse(주소) 방식과 완전히 동일)

auto_collectors(B-2·B-1·B-5·B-6)와 collect_news_events(화면 뉴스 목록)가 같이 쓴다.
"""
from __future__ import annotations

import threading
import time

import feedparser
import requests

CONNECT_TIMEOUT = 10   # 연결까지 (작업 줄 안쪽 제한)
READ_TIMEOUT = 30      # 응답 조각 사이 간격 (작업 줄 안쪽 제한)
TOTAL_TIMEOUT = 60     # 요청 한 번 전체 — 이 시간이 지나면 결과를 기다리지 않는다 (재시도하면 피드 하나 최대 60+30+60초)
# v3.2: 2026-12-08 구글 뉴스가 미국 서버 요청을 대거 거부(뉴스 111건·이벤트 0건) — 거부면 잠깐 쉬었다 1번만 다시, 구글끼리는 간격
RETRY_STATUSES = {429, 500, 502, 503, 504}   # 요청 과다·서버 일시 오류
RETRY_WAIT_DEFAULT = 20   # 서버가 대기 시간을 안 알려주면
RETRY_WAIT_MAX = 30       # 알려줘도 이보다 오래는 안 기다림
GOOGLE_PAUSE = 1.0        # 구글 뉴스 요청 사이 간격(초)


def _download(url: str):
    r = requests.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), headers={"User-Agent": feedparser.USER_AGENT})
    headers = {k.lower(): v for k, v in r.headers.items()}
    headers.setdefault("content-location", r.url)      # 상대 주소 링크를 최종 주소 기준으로 풀기 (옛 방식과 같게)
    f = feedparser.parse(r.content, response_headers=headers)
    f["status"] = r.status_code
    f["href"] = r.url
    return f


def pause_for(url: str, default: float) -> float:
    """다음 요청 전 쉴 시간 — 구글 뉴스는 몰아서 요청하면 거부하므로 간격을 둔다."""
    return max(default, GOOGLE_PAUSE) if "news.google.com" in url else default


def _utcnow():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def _retry_wait(f) -> float:
    """서버가 알려준 대기 시간(초 숫자 또는 날짜 형식), 없거나 못 읽으면 기본값. 상한 RETRY_WAIT_MAX."""
    ra = str((f.get("headers") or {}).get("retry-after", "")).strip()
    if ra.isdigit():
        return min(float(ra), RETRY_WAIT_MAX)
    try:
        from email.utils import parsedate_to_datetime
        secs = (parsedate_to_datetime(ra) - _utcnow()).total_seconds()
        return min(max(secs, 0.0), RETRY_WAIT_MAX)
    except (TypeError, ValueError):
        return RETRY_WAIT_DEFAULT


def get_feed(url: str, deadline: float | None = None):
    """피드 하나를 받아 해석한 결과(FeedParserDict). 결과의 status 는 최종 응답 코드.
    요청 과다(429)·서버 일시 오류(5xx)면 잠깐 기다렸다 1번만 다시 시도하고, 그래도 거부면 그 결과를 그대로 돌려준다(판정은 부르는 쪽).
    연결 실패·시간 초과는 requests 오류(RequestException)로 올린다.
    deadline 은 부르는 쪽의 시간 예산 끝(time.monotonic 기준) — 기다렸다 다시 받을 시간이 없으면 다시 시도하지 않는다
    (재시도 때문에 주간 작업 한도 30분을 넘지 않게, v3.2 검토 반영)."""
    f = _get_once(url)
    if f.get("status") in RETRY_STATUSES:
        wait = _retry_wait(f)
        if deadline is None or time.monotonic() + wait + TOTAL_TIMEOUT <= deadline:
            time.sleep(wait)
            f = _get_once(url)
    return f


def _get_once(url: str):
    box: dict = {}

    def work():
        try:
            box["feed"] = _download(url)
        except BaseException as e:      # 작업 줄 안의 오류를 바깥으로 전달
            box["error"] = e
    t = threading.Thread(target=work, daemon=True)   # 배경용: 버려져도 프로그램 종료를 막지 않음
    t.start()
    t.join(TOTAL_TIMEOUT)
    if t.is_alive():
        raise requests.exceptions.Timeout(f"피드 전체 시간 {TOTAL_TIMEOUT}초 초과")
    if "error" in box:
        raise box["error"]
    return box["feed"]
