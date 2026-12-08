// 데이터 갱신 지연 판정 (v3.2) — 정기 실행이 2주 연속 실패했는데(2026-11-24·12-01) 아무도 몰랐던 일을 막기 위해,
// 화면 데이터 생성 시각(meta.updatedAt, UTC)과 지금 시각을 비교해 오래됐으면 모든 화면 위에 경고를 띄운다.
// 매주 화요일 자동 갱신 + GitHub 지연(관측 최대 약 12시간) 여유 → 정확히 8일이 지나면 경고.
export const STALE_LIMIT_DAYS = 8;
const DAY_MS = 24 * 60 * 60 * 1000;

/** @returns {{stale: boolean, days: number|null}} days = 생성 후 지난 날 수(내림) */
export function staleInfo(updatedAtIso, nowMs, limitDays = STALE_LIMIT_DAYS) {
  const t = updatedAtIso ? Date.parse(updatedAtIso) : NaN;
  if (!Number.isFinite(t)) return { stale: true, days: null };   // 생성 시각을 모르면 경고(안전한 쪽)
  const elapsed = nowMs - t;
  return { stale: elapsed > limitDays * DAY_MS, days: Math.floor(elapsed / DAY_MS) };   // 8일 + 1분이면 경고 (v3.2 검토 반영)
}
