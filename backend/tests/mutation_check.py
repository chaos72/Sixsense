"""돌연변이 시험 — '시험을 시험한다' (v2.6 재발 방지 장치 1-b)

과거에 실제로 있었던 버그를 코드 복사본에 하나씩 되살린 뒤 자동 시험을 돌린다.
시험이 실패해야(= 버그를 잡아야) 정상이다. 버그를 되살렸는데 시험이 통과하면 그 시험은 쓸모없다는 뜻.

사용: backend/.venv/bin/python backend/tests/mutation_check.py   (모두 잡으면 종료코드 0)
"""
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PIPELINES = BACKEND / "pipelines"
SCREEN_CHECK = BACKEND.parent / "frontend" / "scripts" / "screen-check.js"   # 화면 검사 파일 (v3.0.2 — 파이프라인 밖도 시험)
STALENESS = BACKEND.parent / "frontend" / "src" / "utils" / "staleness.js"      # 갱신 지연 경고 계산 (v3.2)

# (이름, 파일, 지금 코드, 되살릴 옛 버그 코드)
MUTATIONS = [
    ("v2.3.2 과거 값 고정 해제 (새 값으로 덮어씀)", "auto_collectors.py",
     'fresh = [r for r in new_data if is_open(r["week"])]',
     'fresh = list(new_data); kept = [r for r in kept if r["week"] not in {x["week"] for x in new_data}]'),
    ("v2.5 오류1 빈 주 재시도 없음 (영구 빈칸)", "auto_collectors.py",
     "return not ft or week > ft or (week not in have and week >= retry_from)",
     "return not ft or week > ft"),
    ("v2.5 오류6 기준 날짜를 현지 날짜로", "auto_collectors.py",
     'else datetime.now(timezone.utc).date()', 'else date.today()'),
    ("v2.5 오류2 B-7 진행 중인 주 포함 (0 표시)", "auto_collectors.py",
     "    # Sum all weeks in range (zero-fill missing)\n    weeks = (END_D - START_D).days // 7 + 1\n    data = []\n    for i in range(weeks):\n        w = snap_to_monday(START_D + timedelta(weeks=i)).isoformat()\n        if w > _last_completed_week():   # 진행 중인 주 제외 — 개수·점수 합은 주가 끝나야 의미 (v2.5)\n            continue\n",
     "    # Sum all weeks in range (zero-fill missing)\n    weeks = (END_D - START_D).days // 7 + 1\n    data = []\n    for i in range(weeks):\n        w = snap_to_monday(START_D + timedelta(weeks=i)).isoformat()\n"),
    ("v2.4.1 A-4 응답 검사 제거 (엉뚱한 표 저장)", "auto_collectors.py",
     'if not all("재고지수" in itm and "반도체" in ind for itm, ind in names):', "if False:"),
    ("v2.3.1 A-1 정규화 없이 가중 (TSMC 98%)", "auto_collectors.py",
     "(0.7 * tsm[w] / bt + 0.3 * umc[w] / bu) * 100", "0.7 * tsm[w] + 0.3 * umc[w]"),
    ("v2.5 네트워크 오류를 '설정 필요'로", "auto_collectors.py",
     "    except requests.exceptions.RequestException as e:", "    except ZeroDivisionError as e:"),
    ("v2.4 숫자 안전장치가 p값 줄여 쓰기 허용", "build_insight.py",
     "(abs(a) >= 1 and abs(x - abs(a)) <= tol)", "abs(x - abs(a)) <= tol"),
    ("v2.5 p값 검정이 항상 합격 쪽 (옛 부호검정처럼 과소)", "honest_backtest.py",
     "return float(1 - stats.t.cdf(dm, df=n - 1))", "return 0.0"),
    ("v2.4 지금 예측에 미래 정보(정답 없는 행) 사용", "honest_backtest.py",
     "train_idx = [j for j in range(n) if not np.isnan(target.iloc[j])]", "train_idx = list(range(n))"),
    ("v2.6 LLM 기사 번호 'N3' 해석 못 함 (뉴스 10건이 조용히 0건)", "collect_news_events.py",
     "return int(m.group()) - 1 if m else -1", "return -1"),
    ("v2.6 화면 뉴스 0건 검사 제거", "data_checks.py",
     "        if not d.get(key):\n            problems.append(f\"화면 데이터에 {label} 0건\")\n", ""),
    ("v2.6 데이터 의미 검사 범위 확인 제거 (492만 통과)", "data_checks.py",
     'out = [v for v in nums if not (rule["lo"] <= v <= rule["hi"])]', "out = []"),
    ("v2.6.1 정책: 오픈소스 모델(llama) 몰래 추가", "gemini_client.py",
     'BULK_MODELS = (', 'BULK_MODELS = ("llama-3.3-70b-versatile", '),
    ("v2.6.1 정책: 호출 주소를 다른 공급자로", "gemini_client.py",
     '_URL = "https://generativelanguage.googleapis.com/', '_URL = "https://api.groq.com/openai/'),
    ("v2.6.1 A-3 한 달 연결 실패를 무시하고 일부 달로 저장", "auto_collectors.py",
     "    if net_errors:\n", "    if False:\n"),
    ("v2.6.1 최신 관측 후퇴 방지 장치 제거", "auto_collectors.py",
     "        why = _regressed(sid, data)\n        if why:\n", "        why = _regressed(sid, data)\n        if False:\n"),
    ("v2.6.2 후퇴 방지 두 번째 검사를 주간 신호에도 적용 (B-2 오탐)", "auto_collectors.py",
     "    if sid in MONTHLY_SIGNALS | QUARTERLY_SIGNALS and nc < oc:\n", "    if nc < oc:\n"),
    ("v2.6.2 뉴스 피드 일부 실패를 무시하고 나머지로 저장 (B-2·B-1·B-5·B-6)", "auto_collectors.py",
     "        if why:\n            raise requests.exceptions.ConnectionError(\n",
     "        if False:\n            raise requests.exceptions.ConnectionError(\n"),
    ("v2.6.3 시간 초과·연결 오류 피드를 건너뛰고 나머지로 저장", "auto_collectors.py",
     '            why = f"{type(e).__name__}: {str(e)[:40]}"\n', "            continue\n"),
    ("v2.6.2 피드 연결 실패(응답 없음)를 정상으로 간주", "auto_collectors.py",
     "    if status is None:\n        return \"응답 없음(연결 실패)\"\n", "    if status is None:\n        return None\n"),
    ("v2.6.3 피드 전체 시간 제한 제거 (조금씩 끝없이 오는 응답에 붙잡힘)", "feeds.py",
     "    t.join(TOTAL_TIMEOUT)\n", "    t.join()\n"),
    ("v2.6.3 신호 피드 시간 예산 제거 (느리지만 성공하는 피드 22개가 작업 한도 초과)", "auto_collectors.py",
     "        if time.monotonic() - started > SIGNAL_FEED_BUDGET:\n", "        if False:\n"),
    ("v2.6.3 뉴스 목록 시간 예산 제거 (느린 피드 여러 개가 작업 한도 초과)", "collect_news_events.py",
     "        if time.monotonic() - started > FEED_BUDGET:\n", "        if False:\n"),
    ("v2.6.3 피드를 대기 시간 제한 없는 옛 방식으로 받기", "auto_collectors.py",
     "            f = feeds.get_feed(url, deadline=started + SIGNAL_FEED_BUDGET)   # 대기 시간 제한·예산 안에서만 재시도\n",
     "            import feedparser\n            f = feedparser.parse(url)\n"),
    ("v3.0.1 화면 금지어에 숫자만 '4.54%' 되살림 (진짜 값 -4.54% 오탐)", "screen-check.js",
     "'GBR ★', 'LSTM ★', 'HistGBR',", "'GBR ★', 'LSTM ★', '4.54%', 'HistGBR',"),
    ("v3.0.2 뉴스·이벤트 글자를 빼지 않음 (실제 기사의 TrendForce 오탐)", "screen-check.js",
     "  for (const s of strings) text = text.split(s).join(' ');\n", ""),
    ("v3.0.2 옛 허위 출처 데이터 검사 제거", "screen-check.js",
     ".flatMap((s) => window.FAKE_SOURCES.filter((n) => String(s.source || '').includes(n))",
     ".flatMap((s) => [].filter((n) => String(s.source || '').includes(n))"),
    ("v3.1 A-5 제외 해제 (닫힌 AWS 계정의 멈춘 값이 화면·검증에 다시 섞임)", "build_frontend_data.py",
     '    "A-5": "데이터 출처 AWS 계정 종료', '    "A-5-off": "데이터 출처 AWS 계정 종료'),
    ("v3.2 요청 과다(429) 거부 시 다시 시도 제거", "feeds.py",
     "    if f.get(\"status\") in RETRY_STATUSES:\n", "    if False:\n"),
    ("v3.2 구글 뉴스 요청 간격 제거 (몰아서 요청 → 거부)", "feeds.py",
     '    return max(default, GOOGLE_PAUSE) if "news.google.com" in url else default\n', "    return default\n"),
    ("v3.2 갱신 지연 경고가 절대 안 뜸 (정기 실행 실패를 아무도 모름)", "staleness.js",
     "  return { stale: elapsed > limitDays * DAY_MS,", "  return { stale: false,"),
    ("v3.2 남은 시간 예산을 보지 않고 다시 시도 (작업 한도 초과 위험)", "feeds.py",
     "        if deadline is None or time.monotonic() + wait + TOTAL_TIMEOUT <= deadline:\n", "        if True:\n"),
    ("v3.2.1 이벤트 대체 판단을 '0건인지'로 되돌림 (자리 채움뿐인데 대체 안 함)", "collect_news_events.py",
     "    if n_llm:\n", "    if events:\n"),
    ("v3.2.1 데이터 검사의 '이벤트가 자리 채움뿐' 항목 제거", "data_checks.py",
     "    if evs and all(", "    if False and all("),
    ("v3.2.1 날씨를 분류 맞추기 뒤에 뺌 (AI 이벤트가 모두 날씨면 자리 채움만 남음)", "collect_news_events.py",
     '    events = [e for e in events if e.get("type") != "기상이변"]\n    extra = [e for e in (extra or []) if e.get("type") != "기상이변"]\n',
     '    extra = list(extra or [])\n'),
    ("v3.2.1 뉴스에 같은 기사 번호 중복 허용", "collect_news_events.py",
     "        if idx in used:                    # 같은 기사가 뉴스에 두 번 나오지 않게 (v3.2.1)\n", "        if False:\n"),
    ("v3.2.1 실제 이벤트 0건인데 기존 파일을 자리 채움으로 덮어씀", "collect_news_events.py",
     "    if real_events(events) == 0 and path.exists():\n", "    if False:\n"),
    ("v3.2.1 키워드 분류기가 '규모' 글자만으로 지진 판정 (투자 규모 기사가 날씨로 빠짐)", "collect_news_events.py",
     '            "지진", "태풍", "쓰나미", "허리케인", "홍수", "화산",\n', '            "지진", "태풍", "쓰나미", "허리케인", "홍수", "화산", "규모",\n'),
    ("v3.2.1 빈 분류를 실제 후보 기사로 채우지 않음 (자리 채움이 실제 기사 자리를 차지)", "collect_news_events.py",
     "        elif ex_cat[cat]:\n", "        elif False:\n"),
    ("v3.2.2 날씨 기사를 다시 이벤트 후보에 넣음 (지진이 난 주에 후보가 날씨로 참)", "collect_news_events.py",
     "        if cat in groups:\n            groups[cat].append(e)\n        else:\n            weather += 1\n",
     "        groups.setdefault(cat, []).append(e)\n"),
    ("v3.2.2 분류별로 번갈아 뽑지 않고 점수순으로만 자름 (국내 반도체·기타가 후보에서 사라짐)", "collect_news_events.py",
     "    ranked = {c: pre_rank(g) for c, g in groups.items()}\n",
     '    ranked = {"물리적 충돌": pre_rank([e for g in groups.values() for e in g])}\n'),
    ("v3.2.2 이번 수집에 실패한 신호를 '정상'으로 표시", "build_frontend_data.py",
     '"kept" if sid in failed else "ok")', '"ok")'),
    ("v3.2.2 공개되는 실패 기록에서 주소·키를 지우지 않음", "auto_collectors.py",
     '_public_reason(r.get("reason") or r["status"])', '(r.get("reason") or r["status"])'),
    ("v3.2.2 A-3 품목번호를 보지 않고 응답 첫 줄을 사용", "auto_collectors.py",
     'dram = [i for i in items if i.get("hsCode") == A3_DRAM_HS and i.get("expDlr")]', "dram = items[:1]"),
    ("v3.2.2 A-3 이름을 다시 '메모리 수출'로 (실제 값은 디램만)", "build_frontend_data.py",
     '"관세청 디램 수출"', '"관세청 메모리 수출"'),
    ("v3.2.2 AI 가 작동했는데 키워드 보충 이벤트에 'LLM 비활성' 표시", "collect_news_events.py",
     '" (키워드 자동 분류 — AI 요약 아님)"', '" (LLM 비활성 — 휴리스틱 요약)"'),
    ("v3.2.2 관세청 오류 응답(결과 코드 이상)을 미발표 달로 간주", "auto_collectors.py",
     '    if code != "00":\n', "    if False:\n"),
    ("v3.2.2 관세청 중간 달이 비거나 깨져도 앞 달 값으로 채워 저장", "auto_collectors.py",
     "    if bad_months:\n", "    if False:\n"),
    ("v3.2.2 공개되는 서버 실행 기록에 실패 주소·키를 그대로 출력", "auto_collectors.py",
     "{_public_reason(r.get('reason') or r['status'], 200)}", "{(r.get('reason') or r['status'])[:200]}"),
    ("v3.2.2 수집에 실패했는데 '원천 데이터 미갱신'으로 표시", "build_frontend_data.py",
     "ref_date, sid, failed.get(sid))", "ref_date, sid)"),
    ("v2.3.1 신선도: 기준금리도 같은 값 검사", "build_frontend_data.py",
     "    if sid in NO_FROZEN_CHECK:\n        return None\n", ""),
]


WORKERS = min(4, max(1, (os.cpu_count() or 2) // 2))   # 동시에 돌리는 수 (v3.2.2 — 한 줄로 돌리면 몇 분씩 걸림)


def _run_tests(edit=None) -> tuple[bool, str]:
    """코드 복사본에서 자동 시험을 돌린다. edit=(파일, 지금 코드, 옛 코드). 반환: (시험 통과 여부, 위치 문제 설명)."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "backend" / "pipelines"   # 실제와 같은 깊이 — 코드가 만드는 폴더가 이 임시 폴더 안에만 생기게
        shutil.copytree(PIPELINES, copy, ignore=shutil.ignore_patterns("__pycache__"))
        screen = Path(tmp) / "screen-check.js"
        shutil.copy(SCREEN_CHECK, screen)
        stale = Path(tmp) / "staleness.js"
        shutil.copy(STALENESS, stale)
        if edit:
            fname, now, old = edit
            f = {"screen-check.js": screen, "staleness.js": stale}.get(fname, copy / fname)
            src = f.read_text()
            n = src.count(now)
            if n != 1:
                # 여러 곳이면 엉뚱한 곳을 바꿀 수 있다(v2.6.2: 새 코드의 같은 문장이 후퇴 방지 대신 바뀌던 문제) → 앞뒤 문맥을 넣어 한 곳으로
                return True, f"위치 {n}곳"
            f.write_text(src.replace(now, old))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", str(BACKEND / "tests")],
                           env={**os.environ, "SIXSENSE_PIPELINES": str(copy), "SIXSENSE_SCREEN_CHECK": str(screen), "SIXSENSE_STALENESS": str(stale)},
                           capture_output=True, text=True, cwd=BACKEND)
        return r.returncode == 0, ""


def main() -> int:
    caught = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        # 버그를 넣지 않은 복사본도 섞어 돌린다 — 동시 실행 부하 때문에 시험이 실패한 것을 '잡음'으로 세지 않기 위해 (v3.2.2)
        jobs, controls = [], []
        for i, m in enumerate(MUTATIONS):
            if i % 10 == 0:
                controls.append(pool.submit(_run_tests))
            jobs.append(pool.submit(_run_tests, m[1:]))
        for (name, *_), job in zip(MUTATIONS, jobs):
            passed, where = job.result()
            if where:
                print(f"  ⚠️ {name}: 되살릴 {where}(정확히 1곳이어야 함) — 목록 갱신 필요")
            elif passed:
                print(f"  ❌ 놓침: {name} — 이 버그를 막는 시험이 없음")
            else:
                caught += 1
                print(f"  ✅ 잡음: {name}")
        broken = sum(not c.result()[0] for c in controls)
    total = len(MUTATIONS)
    print(f"[돌연변이 시험] 되살린 과거 버그 {total}개 중 시험이 잡은 것 {caught}개 · 버그 없는 복사본 {len(controls)}개 중 실패 {broken}개")
    if broken:
        # v3.2~v3.2.1 에서 복사본에 없는 파일을 읽는 시험 하나가 항상 실패해, 모든 버그를 '잡음'으로 잘못 센 사고가 있었다
        print("  ❌ 버그가 없는 코드에서도 시험이 실패 — '잡음' 결과를 믿을 수 없음")
    return 0 if caught == total and not broken else 1


if __name__ == "__main__":
    sys.exit(main())
