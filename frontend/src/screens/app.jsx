import React, { useState, useEffect, useRef, useMemo, useCallback, Fragment } from 'react'
import { Sig } from '../components/components.jsx'
import { Dashboard, SignalCard } from './dashboard.jsx'
import { S003, S004, S007, S009, S011 } from './modals.jsx'
import { PageHead, S006, S008, S010, S012, S014 } from './pages.jsx'
import { TweaksPanel, TweakSection, TweakRadio, useTweaks } from './tweaks-panel.jsx'
import { SIXSENSE_DATA } from '../mocks/data.js'
import { staleInfo } from '../utils/staleness.js'
// USER-REQUESTED EXTENSION (#16) — topbar 마지막 갱신 동적 계산

// Main app — routing, tweaks, layout shell
const TWEAK_DEFAULTS = /*EDITMODE-BEGIN*/{
  "theme": "dark",
  "density": "comfortable",
  "showTweaks": false
}/*EDITMODE-END*/;

function App() {
  // Parse URL params for deep-link (used by Canvas iframes)
  const initial = (() => {
    try {
      const u = new URL(window.location.href);
      const screen = u.searchParams.get("screen") || "S-001";
      const modal = u.searchParams.get("modal");
      const params = {};
      ["tab", "horizon", "newsIdx", "eventIdx", "week", "rowIdx"].forEach(k => {
        const v = u.searchParams.get(k);
        if (v !== null) params[k] = isNaN(+v) ? v : +v;
      });
      return { screen, modal, params };
    } catch (e) { return { screen: "S-001", params: {} }; }
  })();
  
  const FULL_PAGES = ["S-001", "S-006", "S-008", "S-010", "S-012", "S-014"];
  const MODAL_IDS = ["S-003", "S-004", "S-007", "S-009", "S-011"];
  
  const expand = (id, p) => {
    const D = SIXSENSE_DATA;
    const out = { ...p };
    if (p.newsIdx !== undefined) out.news = D.news[p.newsIdx];
    if (p.eventIdx !== undefined) out.event = D.events[p.eventIdx];
    return out;
  };
  
  const startPage = FULL_PAGES.includes(initial.screen) ? initial.screen : "S-001";
  const startStack = (() => {
    if (initial.modal && MODAL_IDS.includes(initial.modal)) return [{ id: initial.modal, params: expand(initial.modal, initial.params) }];
    if (!FULL_PAGES.includes(initial.screen) && MODAL_IDS.includes(initial.screen)) return [{ id: initial.screen, params: expand(initial.screen, initial.params) }];
    return [];
  })();

  const [route, setRoute] = useState({ page: startPage, params: initial.params });
  const [modalStack, setModalStack] = useState(startStack);
  const [t, setTweak] = useTweaks(TWEAK_DEFAULTS);

  useEffect(() => {
    document.documentElement.dataset.theme = t.theme;
    document.documentElement.dataset.density = t.density;
  }, [t.theme, t.density]);

  const onNav = (id, params = {}) => {
    // Modal screens
    const MODAL_IDS = ["S-003", "S-004", "S-007", "S-009", "S-011"];
    if (MODAL_IDS.includes(id)) {
      setModalStack(s => [...s, { id, params }]);
    } else {
      // Full-page screens
      setRoute({ page: id, params });
      setModalStack([]);
      window.scrollTo(0, 0);
    }
  };

  const closeTop = () => setModalStack(s => s.slice(0, -1));
  const goMain = () => { setRoute({ page: "S-001", params: {} }); setModalStack([]); window.scrollTo(0, 0); };

  // Determine current page label
  const pageLabel = (() => {
    const m = {
      "S-001": "메인 대시보드",
      "S-006": "AI 뉴스 분석 전체 목록",
      "S-008": "거시경제 지표 통합 상세",
      "S-010": "글로벌 이벤트 모니터링",
      "S-012": "AI 가격 예측 검증",
      "S-014": "데이터 수집 현황 상세",
    };
    return m[route.page];
  })();

  return (
    <div className="app">
      <Topbar pageLabel={pageLabel} pageId={route.page} onHome={goMain} t={t} setTweak={setTweak} />
      <StaleBanner />
      
      {route.page === "S-001" && <Dashboard onNav={onNav} />}
      {route.page === "S-006" && <S006 onClose={goMain} onNav={onNav} />}
      {route.page === "S-008" && <S008 tab={route.params.tab} onClose={goMain} />}
      {route.page === "S-010" && <S010 onClose={goMain} onNav={onNav} />}
      {route.page === "S-012" && <S012 onClose={goMain} onNav={onNav} />}
      {route.page === "S-014" && <S014 onClose={goMain} />}

      {/* Modal stack */}
      {modalStack.map((m, i) => {
        const isTop = i === modalStack.length - 1;
        const onCloseModal = isTop ? closeTop : () => {};
        const params = m.params || {};
        return (
          <Fragment key={i}>
            {m.id === "S-003" && <S003 tab={params.tab} onClose={onCloseModal} onNav={onNav} />}
            {m.id === "S-004" && <S004 tab={params.tab} onClose={onCloseModal} onNav={onNav} />}
            {m.id === "S-007" && <S007 news={params.news} onClose={onCloseModal} onNav={onNav} />}
            {m.id === "S-009" && <S009 onClose={onCloseModal} />}
            {m.id === "S-011" && <S011 event={params.event} onClose={onCloseModal} onNav={onNav} />}
          </Fragment>
        );
      })}

      <TweaksPanel title="Tweaks" defaultPos="bottom-right">
        <TweakSection title="외관">
          <TweakRadio label="테마" value={t.theme} onChange={(v) => setTweak("theme", v)} options={[{ value: "light", label: "라이트" }, { value: "dark", label: "다크" }]} />
          <TweakRadio label="정보 밀도" value={t.density} onChange={(v) => setTweak("density", v)} options={[{ value: "comfortable", label: "Comfortable" }, { value: "compact", label: "Compact" }]} />
        </TweakSection>
        <TweakSection title="화면 바로가기">
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
            <button className="btn sm" onClick={goMain}>S-001 대시보드</button>
            <button className="btn sm" onClick={() => onNav("S-003", { tab: "A-3" })}>S-003 정형 (A-3)</button>
            <button className="btn sm" onClick={() => onNav("S-004", { tab: "B-1" })}>S-004 비정형 (B-1)</button>
            <button className="btn sm" onClick={() => onNav("S-006")}>S-006 뉴스 목록</button>
            <button className="btn sm" onClick={() => onNav("S-007", { news: SIXSENSE_DATA.news[0] })}>S-007 뉴스 상세</button>
            <button className="btn sm" onClick={() => onNav("S-008", { tab: "fed" })}>S-008 거시경제</button>
            <button className="btn sm" onClick={() => onNav("S-009")}>S-009 8주 전 비교</button>
            <button className="btn sm" onClick={() => onNav("S-010")}>S-010 이벤트 목록</button>
            <button className="btn sm" onClick={() => onNav("S-011", { event: SIXSENSE_DATA.events[0] })}>S-011 이벤트 상세</button>
            <button className="btn sm" onClick={() => onNav("S-012")}>S-012 예측 검증</button>
            <button className="btn sm" onClick={() => onNav("S-014")}>S-014 수집 현황</button>
          </div>
        </TweakSection>
        <TweakSection title="비교 보기">
          <div className="muted" style={{ fontSize: 11, marginBottom: 8 }}>14개 화면을 한눈에 보려면 Design Canvas로 이동.</div>
          <a className="btn sm primary" href="Sixsense Canvas.html" style={{ width: "100%", justifyContent: "center", textDecoration: "none" }}>
            14 화면 일람 (Canvas) →
          </a>
        </TweakSection>
      </TweaksPanel>

      {/* iOS 스타일 하단 탭바 — 좁은 화면(모바일)에서만 표시 (CSS 제어) */}
      <MobileTabBar current={route.page} onNav={onNav} onHome={goMain} />
    </div>
  );
}

// USER-REQUESTED CHANGE (v1.2) — iOS 전용앱 하단 탭바 (모바일 전용, .mobile-tabbar CSS)
function MobileTabBar({ current, onNav, onHome }) {
  const tabs = [
    { id: "S-001", label: "대시보드", icon: "M3 11l9-8 9 8M5 9v11h14V9" },
    { id: "S-006", label: "뉴스", icon: "M4 5h16v14H4zM8 9h8M8 13h8M8 17h5" },
    { id: "S-008", label: "거시", icon: "M4 19V5M4 19h16M8 15l3-4 3 3 4-6" },
    { id: "S-010", label: "이벤트", icon: "M12 3l9 16H3zM12 10v4M12 17h.01" },
    { id: "S-012", label: "검증", icon: "M20 6L9 17l-5-5" },
  ];
  return (
    <nav className="mobile-tabbar" role="navigation" aria-label="주요 화면">
      {tabs.map((tb) => {
        const active = current === tb.id;
        const go = () => (tb.id === "S-001" ? onHome() : onNav(tb.id));
        return (
          <button key={tb.id} className={`mtab ${active ? "active" : ""}`} onClick={go} aria-current={active ? "page" : undefined}>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
              <path d={tb.icon} />
            </svg>
            <span>{tb.label}</span>
          </button>
        );
      })}
    </nav>
  );
}

// v3.2 — 데이터가 오래되면(정기 실행 실패 등) 모든 화면 위에 경고. 평소엔 아무것도 그리지 않는다.
// 확인용: 개발 서버에서만 ?now=2026-12-30 으로 '지금' 날짜를 바꿔 볼 수 있다(실제 사이트에는 영향 없음).
function StaleBanner() {
  let now = Date.now();
  if (import.meta.env.DEV) {
    const q = new URL(window.location.href).searchParams.get("now");
    if (q && Number.isFinite(Date.parse(q))) now = Date.parse(q);
  }
  const { stale, days } = staleInfo(SIXSENSE_DATA.meta.updatedAt, now);
  if (!stale) return null;
  return (
    <div className="stale-banner" role="alert">
      ⚠️ 데이터가 {days == null ? "오래" : `${days}일째`} 갱신되지 않았습니다 (마지막 갱신 {SIXSENSE_DATA.meta.updated}).
      {" "}매주 화요일 자동 갱신이 실패했을 수 있습니다 — 대시보드 아래 '수동 갱신 실행'을 눌러 보세요.
    </div>
  );
}

function Topbar({ pageLabel, pageId, onHome, t, setTweak }) {
  const [time, setTime] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setTime(new Date()), 30000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="topbar">
      <div className="brand" onClick={onHome} style={{ cursor: "pointer" }}>
        <span className="logo">S</span>
        <span>Sixsense</span>
        <span className="sub">Server DRAM Price Intelligence</span>
      </div>
      <div className="crumbs">
        <span>대시보드</span>
        {pageId !== "S-001" && (
          <>
            <span className="sep">/</span>
            <span className="now">{pageLabel}</span>
          </>
        )}
      </div>
      <div className="meta">
        <span><span className="dot"></span>매주 화요일 06:00 자동 수집</span>
        <span className="mono">데이터 기준 · {SIXSENSE_DATA.meta.updated}</span>
        {/* USER-REQUESTED EXTENSION (2026-05-18 #6) — hand-off의 테마 토글 가시성 강화 (.theme-toggle 클래스) */}
        <button
          className="theme-toggle"
          onClick={() => setTweak("theme", t.theme === "dark" ? "light" : "dark")}
          aria-label={t.theme === "dark" ? "라이트 모드로 전환" : "다크 모드로 전환"}
          title={t.theme === "dark" ? "라이트 모드로 전환" : "다크 모드로 전환"}
        >
          <span className="ic">{t.theme === "dark" ? "☀" : "☾"}</span>
          <span>{t.theme === "dark" ? "라이트 모드" : "다크 모드"}</span>
        </button>
      </div>
    </div>
  );
}

// Render

export default App
