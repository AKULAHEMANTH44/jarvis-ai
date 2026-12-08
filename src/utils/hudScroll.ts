export interface HudScrollableElement {
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
  getAttribute?: (name: string) => string | null;
  scrollTo?: (options: { top: number; behavior?: ScrollBehavior }) => void;
}

export interface HudScrollThroughResult {
  scrolled: boolean;
  wrapped: boolean;
  targetLabel: string | null;
  nextScrollTop: number;
}

export const HUD_SCROLL_EVENT_NAME = 'jarvis:hud-scroll-through';

function isScrollable(el: HudScrollableElement): boolean {
  return el.scrollHeight > el.clientHeight + 2;
}

function getPriorityRank(el: HudScrollableElement): number {
  const priority = el.getAttribute?.('data-hud-scroll-priority');
  if (priority === 'high') return 3;
  if (priority === 'medium') return 2;
  if (el.getAttribute?.('data-hud-scroll-target')) return 1;
  return 0;
}

/**
 * Triggers a hands-free scroll-through step on the highest-priority visible
 * scrollable HUD panel (e.g. App Marketplace / Templates list, active HUD drawer,
 * or Command Center viewport). Wraps back to top once the bottom is reached.
 */
export function scrollActiveHudPanels(options?: {
  root?: ParentNode | null;
  candidates?: HudScrollableElement[];
  stepRatio?: number;
  minStepPx?: number;
  emitEvent?: boolean;
}): HudScrollThroughResult {
  const stepRatio = options?.stepRatio ?? 0.65;
  const minStepPx = options?.minStepPx ?? 220;
  const emitEvent = options?.emitEvent ?? true;

  let elements: HudScrollableElement[] = [];
  if (options?.candidates) {
    elements = options.candidates;
  } else if (typeof document !== 'undefined') {
    const root: ParentNode = options?.root ?? document;
    const explicit = Array.from(
      root.querySelectorAll<HTMLElement>('[data-hud-scroll-target]')
    );
    const fallback = Array.from(
      root.querySelectorAll<HTMLElement>('.overflow-y-auto')
    ).filter((el) => !explicit.includes(el));
    elements = [...explicit, ...fallback].filter(
      (el) => el.clientHeight > 0 || isScrollable(el)
    );
  }

  const scrollable = elements
    .filter(isScrollable)
    .sort((a, b) => getPriorityRank(b) - getPriorityRank(a));

  if (scrollable.length === 0) {
    // Still broadcast the scroll-through event so discrete card carousels/lists
    // (such as the marketplace grid when all cards fit in viewport) can advance focus.
    if (emitEvent && typeof window !== 'undefined' && typeof CustomEvent !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent(HUD_SCROLL_EVENT_NAME, {
          detail: { direction: 'UP', wrapped: false, targetLabel: null }
        })
      );
    }
    return {
      scrolled: false,
      wrapped: false,
      targetLabel: null,
      nextScrollTop: 0
    };
  }

  const target = scrollable[0];
  const targetLabel = target.getAttribute?.('data-hud-scroll-target') || 'HUD Panel';
  const maxScrollTop = Math.max(0, target.scrollHeight - target.clientHeight);
  const atBottom = target.scrollTop >= maxScrollTop - 4;

  const stepPx = Math.max(minStepPx, Math.round(target.clientHeight * stepRatio));
  const wrapped = atBottom;
  const nextScrollTop = wrapped ? 0 : Math.min(maxScrollTop, target.scrollTop + stepPx);

  if (typeof target.scrollTo === 'function') {
    target.scrollTo({ top: nextScrollTop, behavior: 'smooth' });
  }
  target.scrollTop = nextScrollTop;

  if (emitEvent && typeof window !== 'undefined' && typeof CustomEvent !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent(HUD_SCROLL_EVENT_NAME, {
        detail: { direction: 'UP', wrapped, targetLabel, nextScrollTop }
      })
    );
  }

  return {
    scrolled: true,
    wrapped,
    targetLabel,
    nextScrollTop
  };
}
