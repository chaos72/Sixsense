// 화면 약 40개(뉴스·이벤트 수에 따라 다름, 최대 43개) 자동 검사 (v2.6 재발 방지 장치 3) — 개발 서버(http://localhost:5173) 탭의 콘솔에서 실행.
// 사용: 이 파일 내용을 실행하면 window.screenCheck 가 준비된다. 한 번 호출이 45초를 넘지 않게 나눠 부른다:
//   await screenCheck(0, 20)   →   await screenCheck(20)      (결과는 호출마다 누적)
// 결과: { 검사한_화면, 전체, bad(금지 표현·콘솔 오류·NaN·모달 미표시·빈 화면), over(모바일 375px 넘침),
//         fcNoFail(예측이 보이는데 '불합격' 없음), 통과 } — 모든 목록이 비어 있어야 통과.
// 화면 목록은 화면 데이터(신호·거시·뉴스·이벤트 수)에서 자동으로 만든다.
// 뉴스·이벤트처럼 바깥에서 들어오는 글자는 금지어 검사에서 뺀다 (v3.0.2) — 실제 기사가 조사기관 'TrendForce' 를
// 인용하자 옛 허위 출처 표시로 오인해 배포가 막혔다. 신호 출처 등 우리가 만드는 글자는 그대로 검사된다.
window.stripExternal = (text, D) => {
  const strings = [];
  const walk = (v) => {
    if (typeof v === 'string') { if (v.trim().length >= 2) strings.push(v.trim()); }
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === 'object') Object.values(v).forEach(walk);
  };
  walk([(D && D.news) || [], (D && D.events) || []]);
  strings.sort((a, b) => b.length - a.length);           // 긴 글자부터 지워 일부만 남는 일이 없게
  for (const s of strings) text = text.split(s).join(' ');
  return text;
};

// 옛 디자인이 신호 출처로 허위 표시하던 실제 기관 이름 (예: "B-6 출처 TrendForce" — 실제론 뉴스 감성 점수).
// 실제 뉴스가 이 기관들을 인용할 수 있으므로 화면 글자가 아니라 신호·거시 데이터의 출처 필드에서 검사한다 (v3.0.2).
window.FAKE_SOURCES = ['Polymarket', 'ICE', 'S&P Global', 'BOK API', 'LME Public', 'DRAMeXchange', 'TrendForce'];
window.fakeSourceHits = (D) =>
  [...((D && D.signalsA) || []), ...((D && D.signalsB) || []), ...((D && D.macro) || []),
   ...((D && D.collection && D.collection.groupA) || []), ...((D && D.collection && D.collection.groupB) || [])]   // S-014 수집 현황 출처 포함
    .flatMap((s) => window.FAKE_SOURCES.filter((n) => String(s.source || '').includes(n)).map((n) => `${s.id}: ${n}`));

window.screenCheck = async (from = 0, to = Infinity) => {
  const D = await import('/src/mocks/data.js').then((m) => m.SIXSENSE_DATA);
  const urls = ['?screen=S-001', '?screen=S-006', '?screen=S-010', '?screen=S-012', '?screen=S-014', '?screen=S-001&modal=S-009'];
  D.macro.forEach((m) => urls.push(`?screen=S-008&tab=${m.id}`));
  D.signalsA.forEach((s) => urls.push(`?screen=S-001&modal=S-003&tab=${s.id}`));
  D.signalsB.forEach((s) => urls.push(`?screen=S-001&modal=S-004&tab=${s.id}`));
  (D.news || []).forEach((_, i) => urls.push(`?screen=S-001&modal=S-007&newsIdx=${i}`));
  (D.events || []).forEach((_, i) => urls.push(`?screen=S-001&modal=S-011&eventIdx=${i}`));
  // v3.2 — 데이터가 오래되면 뜨는 경고 띠: 날짜를 생성 후 20일로 바꾼 화면(개발 서버 전용 ?now=)에서는 보여야 한다
  const staleNow = new Date(Date.parse(D.meta.updatedAt) + 20 * 86400000).toISOString().slice(0, 10);
  // 나머지 화면은 '생성 다음 날'로 고정 — 실제 오늘 날짜(데이터가 묵었는지)에 따라 검사 결과가 바뀌지 않게 (v3.2 검토 반영)
  const freshNow = new Date(Date.parse(D.meta.updatedAt) + 86400000).toISOString();
  urls.push(`?screen=S-001&now=${staleNow}`, `?screen=S-012&now=${staleNow}`);
  // 과거에 화면에 있었던 가짜·허위 표시 — 다시 나타나면 안 됨
  const forbidden = ['현재 계약가', 'DDR5 8Gb', '/ GB', '/GB', 'CLAUDE', 'Claude', '신뢰 81', '신뢰 74', '예측가', 'HITL',
    '저장 & 재학습', 'Graph RAG', '구리 선행', '재학습 시 오차', '가중치 상향', '100% 성공', '재시도 3회', 'Red Alert', '공급과잉',
    'NaN', 'undefined', 'Infinity', '예측분석 인사이트', '정확도 트래킹', 'GBR ★', 'LSTM ★', 'HistGBR', '1~7w', '8~21w', '2026-00',
    'p4d.24xlarge',
    '예측 수치를 표시하지', '예측선 없음', '부호검정', '우연히 이 정도로', '전자부품 재고지수'];
  // 숫자만으로 된 금지어는 넣지 않는다 — 매주 바뀌는 진짜 측정값과 우연히 같아지면 배포가 막힌다
  // (v3.0.1: '4.54%' 가 '미래를 안다면 -4.54%' 를 잡아 10/10·10/13 배포 차단). 옛 허위 표시는 문맥(1~7w · …)으로 막는다.
  const R = (window.__screenCheckResult = from === 0 ? { done: 0, bad: [], over: [], fcNoFail: [] } : window.__screenCheckResult);
  const { bad, over, fcNoFail } = R;
  if (from === 0) { const fs = window.fakeSourceHits(D); if (fs.length) bad.push({ q: 'data:source', hits: fs }); }
  for (const q of urls.slice(from, to)) {
    for (const w of [1280, 375]) {
      const f = document.createElement('iframe');
      f.style.cssText = `position:fixed;left:-5000px;width:${w}px;height:860px`;
      document.body.appendChild(f);
      const errs = [];
      await new Promise((r) => { f.onload = r; f.src = '/' + (q.includes('now=') ? q : `${q}&now=${freshNow}`); });
      const oe = f.contentWindow.console.error;
      f.contentWindow.console.error = (...a) => { errs.push(a.map(String).join(' ').slice(0, 100)); oe.apply(f.contentWindow.console, a); };
      await new Promise((r) => setTimeout(r, 700));
      const d = f.contentDocument, t = d.body.innerText;
      if (w === 1280) {
        const own = window.stripExternal(t, D);   // 뉴스·이벤트 글자를 뺀 '우리가 만든' 글자만
        const hits = forbidden.filter((x) => own.includes(x));
        const nan = [...d.querySelectorAll('svg *')].some((el) => [...el.attributes].some((a) => /NaN/.test(a.value)));
        const noModal = q.includes('modal=') && !d.querySelector('.modal');
        const banner = !!d.querySelector('.stale-banner'), wantBanner = q.includes('now=');
        if (hits.length || errs.length || nan || noModal || t.length < 200 || banner !== wantBanner)
          bad.push({ q, hits, errs, nan, noModal, ...(banner !== wantBanner ? { staleBanner: banner ? '평소인데 경고가 뜸' : '오래됐는데 경고가 없음' } : {}) });
        if ((t.includes('AI 예측') || t.includes('4주 뒤 예측')) && !t.includes('불합격')) fcNoFail.push(q);
      } else {
        const mb = d.querySelector('.modal-body');
        const o = Math.max(d.documentElement.scrollWidth - w, mb ? mb.scrollWidth - mb.clientWidth : 0);
        if (o > 2) over.push({ q, over: o });
      }
      f.remove();
    }
    R.done++;
  }
  return JSON.stringify({ 검사한_화면: R.done, 전체: urls.length, bad, over, fcNoFail,
    통과: R.done === urls.length && !bad.length && !over.length && !fcNoFail.length });
};
"screenCheck 준비 완료 — await screenCheck(0, 20) 후 await screenCheck(20)";
