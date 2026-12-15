/**
 * BonusFlightsBrandHeader Component (`frontend/src/components/layout/BonusFlightsBrandHeader.tsx`)
 * Scoped top-of-page Thailand vacation branding for `BonusFlights` (`#app-header` & `#vacation-hero` only),
 * featuring the Andaman limestone karst & traditional Thai longtail (`Rua Hang Yao`) motif while keeping
 * below-the-hero tokens and surfaces untouched.
 */

export interface BonusFlightsBrandHeaderProps {
  locale: 'he' | 'en';
  adultsCount: number;
  childrenCount: number;
  matmidPointsBalance: number;
}

export function renderBonusFlightsBrandWordmark(locale: 'he' | 'en'): string {
  const isHe = locale === 'he';
  const localTitle = isHe ? 'מתכנן חופשות משפחתיות חכם' : 'Smart Family Vacation Planner';
  return `
    <div class="header-brand" id="header-brand">
      <h1 id="header-title">
        <span class="brand-wordmark" dir="ltr"><span class="brand-wordmark-cap">B</span>onus<span class="brand-wordmark-accent"><span class="brand-wordmark-cap">F</span>lights</span></span>
        <span class="brand-title-sep" aria-hidden="true">·</span>
        <span class="brand-title-local" id="header-title-local">${localTitle}</span>
      </h1>
    </div>
  `;
}
